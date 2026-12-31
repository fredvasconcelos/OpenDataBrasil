"""Provas de retomada, falha e preservação do retângulo nativo SIDRA."""

from __future__ import annotations

import gzip
import hashlib
import json
import runpy
import sys
from dataclasses import replace
from decimal import Decimal
from itertools import product
from pathlib import Path
from typing import Any

import httpx
import polars as pl
import pytest

from odb_ingestion.config import HttpPolicy
from odb_ingestion.http import HttpClient, HttpError
from odb_ingestion.sidra_batch import (
    MAX_DECIMALS,
    SidraPartition,
    apply_classification_availability,
    availability_covers,
    bound_partitions,
    capture_partition,
    combine_periods,
    group_compatible_periods,
    integer_annual_plan,
    plan_coordinates,
    split_partition,
    validate_partition,
)
from odb_processing.values import VALUE_DTYPE


def part() -> SidraPartition:
    """Partição de duas categorias, com uma célula sob sigilo."""
    return SidraPartition(
        "10", "2024", (("1", 1),), (("1", "Pessoas"),), (("2", "Sexo", ("4", "5")),), "abc"
    )


def write_superseded(root: Path, rows: str = "") -> None:
    """Lista de tabelas substituídas (D-12a), obrigatória para o capturador."""
    folder = root / "configs/catalog"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "tabelas-substituidas.toml").write_text('config_version = "1.0.0"\n' + rows)


def test_unidade_monetaria_literal_preserva_descritor_valor_e_sigilo(tmp_path: Path) -> None:
    scope = runpy.run_path(
        str(Path(__file__).resolve().parents[3] / "infrastructure/scripts/carga_sidra_contratos.py")
    )
    descriptor: dict[str, Any] = {
        "Id": 10,
        "Nome": "Receita",
        "Pesquisa": "Teste",
        "TipoPeriodo": "Ano",
        "Periodos": [{"Codigo": 2025}],
        "Variaveis": [
            {
                "Id": 1,
                "Nome": "Receita",
                "Tipo": "Básica",
                "CasasDecimaisArmazenamento": 6,
                "UnidadeMedida": (
                    "Mil Cruzeiros [1974 a 1985, 1990 a 1992], "
                    "Mil Cruzados Novos [1989], Mil Reais [1994 a 2025]"
                ),
            }
        ],
        "NiveisTerritoriais": [{"Id": 1, "QuantidadeUnidadesAtivas": 1}],
        "Classificacoes": [
            {
                "Id": 2,
                "Nome": "Sexo",
                "Categorias": [{"Id": 0, "Nome": "Total"}, {"Id": 5, "Nome": "Mulheres"}],
            }
        ],
    }
    before = json.dumps(descriptor)
    resolved = scope["resolve_native_period_units"](
        descriptor, {"year": "2025", "geography_reference": "dtb-2025"}, {"1": "Mil Reais"}
    )
    assert json.dumps(descriptor) == before
    partition = integer_annual_plan(resolved, "abc", allow_decimals=True)[0]
    body = payload()
    for row in body[1:]:
        row.update(MN="Mil Reais", MC="31", D3C="2025", D3N="2025")
    body[1].update(D4C="0", V="1234.560000")
    raw = json.dumps(body).encode()
    validate_partition(raw, partition)
    source = tmp_path / "values.json"
    source.write_bytes(raw)
    sha = hashlib.sha256(raw).hexdigest()
    (tmp_path / "capture.json").write_text(json.dumps({"sha256": sha}))
    result = scope["materialize"](
        resolved,
        scope["native_catalog"](resolved),
        [
            {
                "raw_path": str(source),
                "sha256": sha,
                "url": "https://apisidra.ibge.gov.br/values/t/10/n1/all/v/1/p/2025/c2/0,5",
                "retrieved_at": "2026-12-04T00:00:00+00:00",
            }
        ],
        tmp_path / "out",
    )
    assert result["rows"] == 2
    observations = pl.read_delta(tmp_path / "out/lakehouse/gold/indicator_observation")
    assert set(observations["value_raw"]) == {"1234.560000", "X"}
    assert observations["value"].is_null().sum() == 1
    assert observations["unit"].unique().to_list() == ["Mil Reais"]


@pytest.mark.parametrize(
    ("unit_text", "year", "variable", "target"),
    [
        ("Mil Reais [1994 a 2024]", "2025", "1", "Mil Reais"),
        ("Mil Reais [1994 a 2025], Mil Reais [2025 a 2026]", "2025", "1", "Mil Reais"),
        ("Mil Reais [2025 a 1994]", "2025", "1", "Mil Reais"),
        ("Mil Reais [1994 a 2025], texto desconhecido", "2025", "1", "Mil Reais"),
        ("Vide categorias da classificação", "2025", "1", "Mil Reais"),
        ("Mil Reais [1994 a 2025]", "2024", "1", "Mil Reais"),
        ("Mil Reais [1994 a 2025]", "2025", "2", "Mil Reais"),
        ("Mil Reais [1994 a 2025]", "2025", "1", "Reais"),
    ],
)
def test_unidade_monetaria_nao_admite_ambiguidade_ou_conversao(
    unit_text: str, year: str, variable: str, target: str
) -> None:
    scope = runpy.run_path(
        str(Path(__file__).resolve().parents[3] / "infrastructure/scripts/carga_sidra_contratos.py")
    )
    descriptor = {"Variaveis": [{"Id": 1, "Tipo": "Básica", "UnidadeMedida": unit_text}]}
    original = json.dumps(descriptor)
    with pytest.raises(ValueError, match=r"Intervalo|Unidade|Somente Mil Reais"):
        scope["resolve_native_period_units"](
            descriptor, {"year": year, "geography_reference": "dtb-2025"}, {variable: target}
        )
    assert json.dumps(descriptor) == original


@pytest.mark.parametrize(
    ("kind", "codes"),
    [
        ("Ano", ["2022", "2024"]),
        ("Mês", ["202201", "202412"]),
        ("Trimestre", ["202201", "202404"]),
    ],
)
def test_recorte_brasil_preserva_periodos_nativos_e_nao_preenche_lacunas(
    kind: str, codes: list[str]
) -> None:
    module = runpy.run_path(
        str(Path(__file__).resolve().parents[3] / "infrastructure/scripts/carga_sidra_contratos.py")
    )
    descriptor: dict[str, Any] = {
        "TipoPeriodo": kind,
        "Periodos": [{"Codigo": code} for code in codes],
        "NiveisTerritoriais": [
            {"Id": 1, "QuantidadeUnidadesAtivas": 1},
            {"Id": 3, "QuantidadeUnidadesAtivas": 27, "QuantidadeUnidadesExtintas": 1},
        ],
        "Variaveis": [{"Id": 1, "Tipo": "Básica", "UnidadeMedida": "Pessoas"}],
        "Classificacoes": [],
    }
    contract: dict[str, Any] = {
        "scope_kind": "brazil_native",
        "period_type": kind,
        "levels": ["1"],
        "periods": codes,
        "geography_reference": "native-descriptor",
    }
    original = json.dumps(descriptor)
    selected, levels = module["current_geography_scope"](descriptor, contract)
    assert levels == (1,)
    assert [str(p["Codigo"]) for p in selected["Periodos"]] == codes
    assert [n["Id"] for n in selected["NiveisTerritoriais"]] == [1]
    assert json.dumps(descriptor) == original
    invalid: list[dict[str, Any]] = [
        {"levels": ["1", "3"]},
        {"periods": [codes[0], codes[0]]},
        {"periods": ["2023"]},
        {"geography_reference": "dtb-2025"},
    ]
    for changed in invalid:
        with pytest.raises(ValueError, match=r"Recorte nacional|períodos nativos|Período não"):
            module["current_geography_scope"](descriptor, {**contract, **changed})
    descriptor["Variaveis"][0]["PeriodoDisponibilidadeExcecao"] = "2022"
    with pytest.raises(ValueError, match="Disponibilidade"):
        module["current_geography_scope"](descriptor, contract)


def payload() -> list[dict[str, str]]:
    """Resposta completa sem reconstruir o sigilo a partir da outra célula."""
    return [
        {
            "NC": "Nível Territorial (Código)",
            "NN": "Nível Territorial",
            "MC": "Unidade de Medida (Código)",
            "MN": "Unidade de Medida",
            "V": "Valor",
            "D1C": "Brasil (Código)",
            "D1N": "Brasil",
            "D2C": "Variável (Código)",
            "D2N": "Variável",
            "D3C": "Ano (Código)",
            "D3N": "Ano",
            "D4C": "Sexo (Código)",
            "D4N": "Sexo",
        },
        *[
            {
                "NC": "1",
                "NN": "Brasil",
                "MC": "45",
                "MN": "Pessoas",
                "V": v,
                "D1C": "1",
                "D1N": "Brasil",
                "D2C": "1",
                "D2N": "População",
                "D3C": "2024",
                "D3N": "2024",
                "D4C": c,
                "D4N": c,
            }
            for c, v in [("4", "-"), ("5", "X")]
        ],
    ]


@pytest.mark.parametrize(
    "defeito", ["vazio", "parcial", "duplicado", "unidade", "periodo", "categoria", "dimensao"]
)
def test_recusa_respostas_incompletas_ou_fora_do_contrato(defeito: str) -> None:
    """HTTP 200 não aprova omissão nem troca de uma coordenada."""
    raw = payload()
    if defeito == "vazio":
        raw = raw[:1]
    elif defeito == "parcial":
        raw.pop()
    elif defeito == "duplicado":
        raw[-1] = raw[1].copy()
    elif defeito == "unidade":
        raw[-1]["MN"] = "Unidades"
    elif defeito == "periodo":
        raw[-1]["D3C"] = "2023"
    elif defeito == "categoria":
        raw[-1]["D4C"] = "999"
    else:
        raw[0]["D5C"] = "Eixo omitido (Código)"
    with pytest.raises(
        ValueError,
        match=r"SIDRA|Cabeçalho|Coordenada|Variável|Nível|Categoria|dimensões|incompleto",
    ):
        validate_partition(json.dumps(raw).encode(), part())


def test_reentrega_integral_nao_repete_http_e_recusa_bytes_alterados(tmp_path: Path) -> None:
    """Checkpoint exige checksum e contrato; não é só um sinalizador de sucesso."""
    calls = []

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request.url)
        return httpx.Response(200, json=payload())

    with HttpClient(HttpPolicy(min_interval_s=0), transport=httpx.MockTransport(handle)) as http:
        first = capture_partition(part(), tmp_path, http)
        again = capture_partition(part(), tmp_path, http)
        assert first["rows"] == 2
        assert again["reused"]
        assert again["downloaded_bytes"] == 0
        assert len(calls) == 1
        (tmp_path / "values.json").write_text("[]")
        with pytest.raises(ValueError, match="Bronze diverge"):
            capture_partition(part(), tmp_path, http)
        assert len(calls) == 1


def test_reutiliza_gzip_sem_http_e_revalida_contrato_e_sha(tmp_path: Path) -> None:
    def recusar_http(_: httpx.Request) -> httpx.Response:
        pytest.fail("A retomada não deve consultar a fonte")

    original = httpx.Response(200, json=payload()).content
    dados = gzip.compress(original)
    corpo = tmp_path / "values.json.gz"
    corpo.write_bytes(dados)
    manifesto = {
        "partition_sha256": part().key,
        "sha256": hashlib.sha256(original).hexdigest(),
        "stored_as": "gzip",
        "stored_sha256": hashlib.sha256(dados).hexdigest(),
    }
    (tmp_path / "capture.json").write_text(json.dumps(manifesto))
    with HttpClient(
        HttpPolicy(min_interval_s=0), transport=httpx.MockTransport(recusar_http)
    ) as http:
        resultado = capture_partition(part(), tmp_path, http)
        assert resultado == {**manifesto, "reused": True, "downloaded_bytes": 0}
        assert not (tmp_path / "values.json").exists()
        with pytest.raises(ValueError, match="Contrato alterado"):
            capture_partition(replace(part(), period="2023"), tmp_path, http)
        with pytest.raises(ValueError, match="Cabeçalho SIDRA"):
            capture_partition(part(), tmp_path, http, period_type="Mês")
        corpo.write_bytes(dados[:-1])
        with pytest.raises(ValueError, match="Bronze diverge do checkpoint"):
            capture_partition(part(), tmp_path, http)


def test_gzip_sem_manifesto_e_preservado_antes_do_download(tmp_path: Path) -> None:
    dados = b"captura interrompida"
    (tmp_path / "values.json.gz").write_bytes(dados)
    resposta = httpx.Response(200, json=payload())
    with HttpClient(
        HttpPolicy(min_interval_s=0), transport=httpx.MockTransport(lambda _: resposta)
    ) as http:
        resultado = capture_partition(part(), tmp_path, http)
    assert not resultado["reused"]
    assert (tmp_path / "values.json").read_bytes() == resposta.content
    assert not (tmp_path / "values.json.gz").exists()
    assert [p.read_bytes() for p in tmp_path.glob("uncommitted-*.json.gz")] == [dados]
    assert "stored_as" not in json.loads((tmp_path / "capture.json").read_text())


def test_resposta_parcial_nao_cria_checkpoint_e_retoma_preservando_original(tmp_path: Path) -> None:
    """A captura defeituosa fica como evidência e uma resposta válida conclui a partição."""
    responses = [payload()[:2], payload()]
    with HttpClient(
        HttpPolicy(min_interval_s=0),
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=responses.pop(0))),
    ) as http:
        with pytest.raises(ValueError, match="incompleto"):
            capture_partition(part(), tmp_path, http)
        assert not (tmp_path / "capture.json").exists()
        capture_partition(part(), tmp_path, http)
    assert len(list(tmp_path.glob("uncommitted-*.json"))) == 1


def test_plano_preserva_todos_os_eixos_periodos_e_variaveis_basicas() -> None:
    """Seis eixos não são reduzidos a marginais; dimensões excedentes continuam explícitas."""
    desc: dict[str, Any] = {
        "Id": 10,
        "TipoPeriodo": "Ano",
        "Periodos": [{"Codigo": 2023}, {"Codigo": 2024}],
        "Variaveis": [
            {"Id": 1, "Tipo": "Básica", "UnidadeMedida": "Pessoas", "CasasDecimaisArmazenamento": 0}
        ],
        "NiveisTerritoriais": [{"Id": 1, "QuantidadeUnidadesAtivas": 1}],
        "Classificacoes": [
            {"Id": n, "Nome": str(n), "Categorias": [{"Id": 0}, {"Id": 1}]} for n in range(6)
        ],
    }
    plan = integer_annual_plan(desc, "abc")
    assert len(plan) == 2
    assert all(p.expected_rows == 64 for p in plan)
    assert all(len(p.classifications) == 6 for p in plan)
    desc["Variaveis"][0]["CasasDecimaisArmazenamento"] = 5
    with pytest.raises(ValueError, match="Precisão"):
        integer_annual_plan(desc, "abc")


def test_particoes_de_seis_eixos_cobrem_produto_sem_intersecao() -> None:
    """O particionamento conserva os seis cruzamentos, sem fabricar marginais."""
    original = SidraPartition(
        "10",
        "2024",
        (("1", 1),),
        (("1", "Pessoas"),),
        tuple((str(n), str(n), ("0", "1", "2")) for n in range(6)),
        "abc",
    )
    shards = split_partition(original, max_values=20)
    observed: set[tuple[str, ...]] = set()
    for shard in shards:
        assert shard.expected_rows <= 20
        coords = set(product(*(c[2] for c in shard.classifications)))
        assert not observed.intersection(coords)
        observed.update(coords)
    assert observed == set(product(*(c[2] for c in original.classifications)))


def test_agrupa_anos_sem_alterar_as_coordenadas_e_recusa_unidades_diferentes() -> None:
    """Aceleração reduz chamadas, preservando todos os anos e suas células."""
    parts = [replace(part(), period=str(y)) for y in range(2000, 2024)]
    grouped = combine_periods(parts)
    assert len(grouped) == 3
    assert sum(p.expected_rows for p in grouped) == 48
    assert [year for p in grouped for year in p.period.split(",")] == [
        str(y) for y in range(2000, 2024)
    ]
    parts[-1] = replace(parts[-1], variables=(("1", "Unidades"),))
    with pytest.raises(ValueError, match="não se agrupam"):
        combine_periods(parts)


def test_calendario_mensal_exige_rotulo_e_contrato_corretos() -> None:
    """Código mensal não é convertido em ano nem validado com cabeçalho anual."""
    monthly = replace(part(), period="202401")
    raw = payload()
    raw[0]["D3C"] = "Mês (Código)"
    raw[0]["D3N"] = "Mês"
    for row in raw[1:]:
        row["D3C"] = "202401"
    content = json.dumps(raw).encode()
    assert validate_partition(content, monthly, period_type="Mês")["rows"] == 2
    with pytest.raises(ValueError, match="Cabeçalho"):
        validate_partition(content, monthly)


def test_notas_revisadas_preservam_texto_e_nao_liberam_excecoes() -> None:
    """Revisão de notas só libera sua própria barreira; não muda os números."""
    desc: dict[str, Any] = {
        "Id": 100,
        "Nome": "Medida oficial de teste",
        "Pesquisa": "Pesquisa de teste",
        "TipoPeriodo": "Ano",
        "Nota": "1 - Dados da Amostra<br>Unidade de Consumo &amp; família",
        "Periodos": [{"Codigo": 2024}],
        "Variaveis": [{"Id": 1, "Nome": "Pessoas", "Tipo": "Básica", "UnidadeMedida": "Pessoas"}],
        "NiveisTerritoriais": [{"Id": 1, "QuantidadeUnidadesAtivas": 1}],
        "Classificacoes": [],
    }
    original = json.dumps(desc)
    with pytest.raises(ValueError, match="notas"):
        integer_annual_plan(desc, "abc")
    assert integer_annual_plan(desc, "abc", reviewed_notes=True)[0].expected_rows == 1
    scope = runpy.run_path(
        str(Path(__file__).resolve().parents[3] / "infrastructure/scripts/carga_sidra_contratos.py")
    )
    catalog = scope["native_catalog"](desc)
    assert "1 - Dados da Amostra" in catalog.indicators[0].caveats
    assert "Unidade de Consumo & família" in catalog.indicators[0].caveats
    assert json.dumps(desc) == original
    desc["Variaveis"][0]["PeriodoDisponibilidadeExcecao"] = "2024"
    with pytest.raises(ValueError, match="disponibilidade"):
        integer_annual_plan(desc, "abc", reviewed_notes=True)


@pytest.mark.parametrize("permitted_levels", [["1"], ["1", "2"]])
def test_disponibilidade_territorial_preserva_so_totais_reais_nos_niveis_restritos(
    permitted_levels: list[str],
) -> None:
    """Detalhe só nos níveis permitidos; todos os territórios e o outro eixo ficam."""
    original = SidraPartition(
        "10",
        "2013",
        (("1", 1), ("2", 5), ("3", 27)),
        (("1", "Pessoas"),),
        (("1", "Situação", ("6795", "1", "2")), ("2", "Sexo", ("0", "4", "5"))),
        "abc",
    )
    restricted = apply_classification_availability(
        [original], {"1": permitted_levels}, {"1": "6795"}
    )
    assert len(restricted) == 2
    detailed = sum(n for level, n in original.levels if level in permitted_levels)
    assert sum(p.expected_rows for p in restricted) == detailed * 9 + (33 - detailed) * 3
    assert {level for p in restricted for level, count in p.levels} == {"1", "2", "3"}
    for p in restricted:
        assert p.classifications[1] == original.classifications[1]
        if p.levels[0][0] not in permitted_levels:
            assert p.classifications[0][2] == ("6795",)
    with pytest.raises(ValueError, match="Total real"):
        apply_classification_availability([original], {"1": ["1"]}, {"1": "inventado"})
    with pytest.raises(ValueError, match="classificação ausente"):
        apply_classification_availability([original], {"999": ["1"]}, {"999": "0"})
    parts = [*restricted, *(replace(p, period="2019") for p in restricted)]
    grouped = group_compatible_periods(parts)
    assert len(grouped) == 2
    assert plan_coordinates(grouped) == plan_coordinates(parts)
    assert plan_coordinates(grouped[:-1]) != plan_coordinates(parts)
    decoded = [SidraPartition(**json.loads(json.dumps(p.__dict__))) for p in grouped]
    assert plan_coordinates(decoded) == plan_coordinates(parts)


def test_orcamento_e_particionamento_depois_das_restricoes_nao_perdem_coordenadas() -> None:
    descriptor: dict[str, Any] = {
        "Id": 10,
        "TipoPeriodo": "Ano",
        "Periodos": [{"Codigo": 2023}, {"Codigo": 2024}],
        "Variaveis": [{"Id": v, "Tipo": "Básica", "UnidadeMedida": "Pessoas"} for v in (1, 2)],
        "NiveisTerritoriais": [
            {"Id": level, "QuantidadeUnidadesAtivas": count}
            for level, count in [(1, 1), (2, 5), (3, 27)]
        ],
        "Classificacoes": [
            {"Id": 1, "Nome": "Situação", "Categorias": [{"Id": c} for c in range(3)]},
            {"Id": 2, "Nome": "Faixa de teste", "Categorias": [{"Id": c} for c in range(1000)]},
        ],
    }
    with pytest.raises(ValueError, match="Volume"):
        integer_annual_plan(descriptor, "abc", max_table_values=150000)
    logical = integer_annual_plan(
        descriptor, "abc", max_table_values=150000, defer_value_budget=True
    )
    with pytest.raises(ValueError, match="Volume"):
        bound_partitions(logical, max_table_values=150000)
    restricted = apply_classification_availability(logical, {"1": ["1"]}, {"1": "0"})
    physical = group_compatible_periods(bound_partitions(restricted, max_table_values=150000))
    assert sum(p.expected_rows for p in physical) == 140000
    assert all(p.expected_rows <= 40000 for p in physical)
    expected = {
        (period, str(level), geo, str(var), str(first), str(second))
        for period in ("2023", "2024")
        for level, count in [(1, 1), (2, 5), (3, 27)]
        for geo in range(count)
        for var in (1, 2)
        for first in range(3)
        if level == 1 or first == 0
        for second in range(1000)
    }
    actual = [
        (period, level, geo, var, first, second)
        for p in physical
        for period in p.period.split(",")
        for level, count in p.levels
        for geo in range(count)
        for var, unit in p.variables
        for first in p.classifications[0][2]
        for second in p.classifications[1][2]
    ]
    assert len(actual) == len(set(actual)) == len(expected)
    assert set(actual) == expected
    descriptor["Variaveis"][0]["PeriodoDisponibilidadeExcecao"] = "2024"
    with pytest.raises(ValueError, match="disponibilidade"):
        integer_annual_plan(descriptor, "abc", defer_value_budget=True)


def test_duas_classificacoes_com_disponibilidades_distintas_nao_perdem_os_demais_eixos() -> None:
    original = SidraPartition(
        "10",
        "2019",
        (("1", 1), ("2", 5), ("3", 27)),
        (("1", "Pessoas"),),
        (("1", "Situação", ("6795", "1", "2")), ("2", "Instrução", ("0", "4", "5"))),
        "abc",
    )
    parts = apply_classification_availability(
        [original], {"1": ["1", "2"], "2": ["1"]}, {"1": "6795", "2": "0"}
    )
    assert sum(p.expected_rows for p in parts) == 9 + 5 * 3 + 27
    by_level = {level: p for p in parts for level, count in p.levels}
    assert by_level["1"].classifications == original.classifications
    assert by_level["2"].classifications == (
        original.classifications[0],
        ("2", "Instrução", ("0",)),
    )
    assert by_level["3"].classifications == (
        ("1", "Situação", ("6795",)),
        ("2", "Instrução", ("0",)),
    )


@pytest.mark.parametrize("failure", ["timeout", "403"])
def test_onda_avanca_apos_timeout_mas_interrompe_quando_fonte_bloqueia(  # noqa: PLR0915 - cenário integrado: rede, Delta e retomada por hash
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    """Duas tabelas reais do pipeline, com rede simulada e Silver/Gold Delta reais."""
    index = {}
    table_rows = []
    reviewed = {}
    for tid in (1, 2):
        descriptor = {
            "Id": tid,
            "Nome": "Tabela de teste",
            "Pesquisa": "Teste",
            "TipoPeriodo": "Ano",
            "Nota": "1 - Dados da Amostra",
            "Periodos": [{"Codigo": 2024}],
            "Variaveis": [
                {"Id": 1, "Nome": "População", "Tipo": "Básica", "UnidadeMedida": "Pessoas"}
            ],
            "NiveisTerritoriais": [{"Id": 1, "QuantidadeUnidadesAtivas": 1}],
            "Classificacoes": [
                {
                    "Id": 2,
                    "Nome": "Sexo",
                    "Categorias": [{"Id": 0, "Nome": "Total"}, {"Id": 5, "Nome": "Mulheres"}],
                }
            ],
        }
        raw = json.dumps(descriptor).encode()
        path = f"desc-{tid}.json"
        (tmp_path / path).write_bytes(raw)
        sha = hashlib.sha256(raw).hexdigest()
        index[path] = {"sha256": sha, "bytes": len(raw)}
        table_rows.append(f"{tid},{sha}")
        reviewed[str(tid)] = {
            "notes_sha256": hashlib.sha256(
                json.dumps(["1 - Dados da Amostra"], sort_keys=True, ensure_ascii=False).encode()
            ).hexdigest(),
            "descriptor_sha256": sha,
        }
    review_file = tmp_path / "reviewed.json"
    review_file.write_text(json.dumps(reviewed))
    metadata = tmp_path / "data/logs/dimensionamento-sidra-20261202"
    metadata.mkdir(parents=True)
    (metadata / "indice-entradas-dimensionamento.json").write_text(json.dumps(index))
    catalog = tmp_path / "docs/data_catalog/execucao-integral-sidra-2026-12-02"
    catalog.mkdir(parents=True)
    (catalog / "registro-tabelas.csv").write_text(
        "tabela,sha256_descritor\n" + "\n".join(table_rows) + "\n"
    )
    write_superseded(tmp_path)
    called = []

    def handler(request: httpx.Request) -> httpx.Response:
        called.append(request.url.path)
        if "/t/1/" in request.url.path:
            if failure == "timeout":
                raise httpx.ReadTimeout("fonte demorou", request=request)
            return httpx.Response(403, content=b"bloqueado")
        assert "/t/2/" in request.url.path
        body = payload()
        body[1]["D4C"], body[1]["D4N"] = "0", "Total"
        return httpx.Response(200, json=body)

    scope = runpy.run_path(
        str(Path(__file__).resolve().parents[3] / "infrastructure/scripts/carga_sidra_contratos.py")
    )
    main = scope["main"]
    monkeypatch.setitem(
        main.__globals__,
        "HttpClient",
        lambda policy: HttpClient(policy, transport=httpx.MockTransport(handler)),
    )
    out = tmp_path / "out"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "carga",
            "--root",
            str(tmp_path),
            "--out",
            str(out),
            "--execute",
            "--reviewed-notes",
            str(review_file),
        ],
    )
    if failure == "403":
        with pytest.raises(HttpError):
            main()
    else:
        main()
    queue = json.loads((out / "queue.json").read_text())
    assert queue["1"]["state"] == "impedido_execucao"
    if failure == "timeout":
        assert queue["2"]["state"] == "gold_isolada_reconciliada"
        assert json.loads((out / "t2/candidate.json").read_text())["rows"] == 2
        assert len(called) == 2
    else:
        assert queue["2"]["state"] == "planejado_basicas"
        assert len(called) == 1
        assert not (out / "t2/candidate.json").exists()

    # Uma inspeção sem o arquivo de notas não apaga falhas nem Gold já conciliada.
    monkeypatch.setattr(sys, "argv", ["carga", "--root", str(tmp_path), "--out", str(out)])
    main()
    resumed = json.loads((out / "queue.json").read_text())
    assert resumed["1"] == queue["1"]
    if failure == "timeout":
        assert resumed["2"] == queue["2"]
    assert len(called) == (2 if failure == "timeout" else 1)

    # Já um descritor novo não pode herdar o resultado da versão antiga.
    changed = json.loads((tmp_path / "desc-1.json").read_text())
    changed["Nome"] = "Nova versão oficial de teste"
    raw = json.dumps(changed).encode()
    (tmp_path / "desc-1.json").write_bytes(raw)
    sha = hashlib.sha256(raw).hexdigest()
    index["desc-1.json"] = {"sha256": sha, "bytes": len(raw)}
    (metadata / "indice-entradas-dimensionamento.json").write_text(json.dumps(index))
    (catalog / "registro-tabelas.csv").write_text(
        f"tabela,sha256_descritor\n1,{sha}\n2,{reviewed['2']['descriptor_sha256']}\n"
    )
    main()
    refreshed = json.loads((out / "queue.json").read_text())
    assert refreshed["1"]["state"] == "impedido_contrato_ou_orcamento"
    assert refreshed["1"]["descriptor_sha256"] == sha
    if failure == "timeout":
        assert refreshed["2"] == queue["2"]


def test_recorte_municipal_exige_ano_e_niveis_publicados_sem_mutar_descritor() -> None:
    scope = runpy.run_path(
        str(Path(__file__).resolve().parents[3] / "infrastructure/scripts/carga_sidra_contratos.py")
    )
    descriptor: dict[str, Any] = {
        "TipoPeriodo": "Ano",
        "Periodos": [{"Codigo": 2024}, {"Codigo": 2025}],
        "NiveisTerritoriais": [{"Id": 1}, {"Id": 6}, {"Id": 8}],
    }
    original = json.dumps(descriptor)
    contract = {"year": "2025", "levels": ["1", "6"], "geography_reference": "dtb-2025"}
    selected, levels = scope["current_geography_scope"](descriptor, contract)
    assert selected["Periodos"] == [{"Codigo": 2025}]
    assert [n["Id"] for n in selected["NiveisTerritoriais"]] == [1, 6]
    assert levels == (1, 6)
    assert json.dumps(descriptor) == original
    for invalid in [
        {**contract, "year": "2024"},
        {**contract, "levels": ["1", "6", "8"]},
        {**contract, "levels": ["1", "3", "6"]},
        {**contract, "geography_reference": "outra-referencia"},
    ]:
        with pytest.raises(ValueError, match=r"contrato|2025|[Rr]eferência"):
            scope["current_geography_scope"](descriptor, invalid)


@pytest.mark.parametrize(
    ("period_type", "codes", "invalid"),
    [("Mês", ["202501", "202512"], "202513"), ("Trimestre", ["202501", "202503"], "202505")],
)
def test_recorte_municipal_preserva_calendario_explicito_sem_criar_periodos(
    period_type: str, codes: list[str], invalid: str
) -> None:
    scope = runpy.run_path(
        str(Path(__file__).resolve().parents[3] / "infrastructure/scripts/carga_sidra_contratos.py")
    )
    descriptor = {
        "TipoPeriodo": period_type,
        "Periodos": [{"Codigo": "202401"}, *({"Codigo": code} for code in codes)],
        "NiveisTerritoriais": [{"Id": 1}, {"Id": 6}],
    }
    contract = {"year": "2025", "levels": ["1", "6"], "geography_reference": "dtb-2025"}
    original = json.dumps(descriptor)
    with pytest.raises(ValueError, match="2025"):
        scope["current_geography_scope"](descriptor, contract)
    explicit = {**contract, "period_type": period_type}
    selected, levels = scope["current_geography_scope"](descriptor, explicit)
    assert selected["Periodos"] == [{"Codigo": code} for code in codes]
    assert levels == (1, 6)
    assert json.dumps(descriptor) == original
    for bad in [[*codes, codes[0]], [invalid]]:
        with pytest.raises(ValueError, match="calendário nativo"):
            scope["current_geography_scope"](
                {**descriptor, "Periodos": [{"Codigo": code} for code in bad]}, explicit
            )


@pytest.mark.parametrize(
    ("text", "kind", "periods", "expected"),
    [
        ("dezembro 2020 a outubro 2026", "Mês", ["202501", "202512"], True),
        ("dezembro 2020 a outubro 2026", "Mês", ["202011"], False),
        (
            "janeiro 2025 a março 2025, julho 2025 a dezembro 2025",
            "Mês",
            ["202503", "202507"],
            True,
        ),
        ("janeiro 2025 a março 2025, julho 2025 a dezembro 2025", "Mês", ["202504"], False),
        (
            "1º trimestre 2012 a 1º trimestre 2020, 2º trimestre 2022 a 3º trimestre 2026",
            "Trimestre",
            ["202501", "202504"],
            True,
        ),
        (
            "1º trimestre 2012 a 1º trimestre 2020, 2º trimestre 2022 a 3º trimestre 2026",
            "Trimestre",
            ["202101"],
            False,
        ),
        ("2020 a 2026", "Ano", ["2025"], True),
        ("2020 a 2026", "Ano", ["2027"], False),
        ("2026 a 2020", "Ano", ["2025"], False),
        ("desde 2020", "Ano", ["2025"], False),
        ("janeiro 2025", "Trimestre", ["202501"], False),
        ("", "Trimestre", ["202505"], False),
        ("", "Mês", [], False),
        (True, "Mês", ["202501"], False),
    ],
)
def test_intervalos_oficiais_nao_preenchem_lacunas_ou_inventam_calendario(
    text: Any, kind: str, periods: list[str], expected: bool
) -> None:
    assert availability_covers(text, kind, periods) is expected


def test_recorte_2025_confere_intervalos_de_nivel_variavel_categoria_sem_mutar_origem() -> None:
    scope = runpy.run_path(
        str(Path(__file__).resolve().parents[3] / "infrastructure/scripts/carga_sidra_contratos.py")
    )
    availability = "1º trimestre 2012 a 1º trimestre 2020, 2º trimestre 2022 a 3º trimestre 2026"
    descriptor: dict[str, Any] = {
        "TipoPeriodo": "Trimestre",
        "Periodos": [{"Codigo": code} for code in (202501, 202502, 202503, 202504)],
        "NiveisTerritoriais": [{"Id": 6, "PeriodoDisponibilidadeExcecao": availability}],
        "Variaveis": [{"Id": 1, "Tipo": "Básica", "PeriodoDisponibilidadeExcecao": availability}],
        "Classificacoes": [
            {"Id": 2, "Categorias": [{"Id": 3, "PeriodoDisponibilidadeExcecao": availability}]}
        ],
    }
    original = json.dumps(descriptor)
    contract = {
        "year": "2025",
        "levels": ["6"],
        "geography_reference": "dtb-2025",
        "period_type": "Trimestre",
    }
    selected, _ = scope["current_geography_scope"](descriptor, contract)
    assert selected["NiveisTerritoriais"][0]["PeriodoDisponibilidadeExcecao"] == ""
    assert selected["Variaveis"][0]["PeriodoDisponibilidadeExcecao"] == ""
    assert selected["Classificacoes"][0]["Categorias"][0]["PeriodoDisponibilidadeExcecao"] == ""
    assert json.dumps(descriptor) == original
    for level in ["NiveisTerritoriais", "Variaveis"]:
        bad = {
            **descriptor,
            level: [
                {
                    **descriptor[level][0],
                    "PeriodoDisponibilidadeExcecao": "2º trimestre 2025 a 4º trimestre 2025",
                }
            ],
        }
        with pytest.raises(ValueError, match="Disponibilidade oficial"):
            scope["current_geography_scope"](bad, contract)


def test_recorte_2025_de_niveis_comuns_exige_contrato_core_explicito() -> None:
    scope = runpy.run_path(
        str(Path(__file__).resolve().parents[3] / "infrastructure/scripts/carga_sidra_contratos.py")
    )
    descriptor = {
        "TipoPeriodo": "Ano",
        "Periodos": [{"Codigo": 2024}, {"Codigo": 2025}],
        "NiveisTerritoriais": [{"Id": 1}, {"Id": 3}, {"Id": 8}],
    }
    original = json.dumps(descriptor)
    contract = {"year": "2025", "levels": ["1", "3"], "geography_reference": "dtb-2025"}
    with pytest.raises(ValueError, match="contrato municipal"):
        scope["current_geography_scope"](descriptor, contract)
    selected, levels = scope["current_geography_scope"](
        descriptor, {**contract, "scope_kind": "core"}
    )
    assert levels == (1, 3)
    assert selected["Periodos"] == [{"Codigo": 2025}]
    assert [n["Id"] for n in selected["NiveisTerritoriais"]] == [1, 3]
    assert json.dumps(descriptor) == original
    for invalid in [
        {**contract, "scope_kind": "outro"},
        {**contract, "scope_kind": "core", "levels": ["1", "8"]},
        {**contract, "scope_kind": "core", "levels": []},
        {**contract, "scope_kind": "core", "year": "2024"},
    ]:
        with pytest.raises(ValueError, match=r"Recorte municipal|Níveis fora"):
            scope["current_geography_scope"](descriptor, invalid)


def test_selecao_quantitativa_explicita_preserva_ids_e_nao_altera_dados_qualitativos() -> None:
    scope = runpy.run_path(
        str(Path(__file__).resolve().parents[3] / "infrastructure/scripts/carga_sidra_contratos.py")
    )
    descriptor = {
        "Variaveis": [
            {"Id": 1, "Tipo": "Básica", "Nome": "Medida numérica"},
            {"Id": 2, "Tipo": "Básica", "Nome": "Existência declarada"},
            {"Id": 3, "Tipo": "Percentual do total geral", "Nome": "Percentual"},
        ]
    }
    original = json.dumps(descriptor)
    selected = scope["select_basic_variables"](descriptor, ["1"])
    assert selected["Variaveis"] == [descriptor["Variaveis"][0]]
    assert json.dumps(descriptor) == original
    for invalid in [[], ["1", "1"], ["3"], ["999"]]:
        with pytest.raises(ValueError, match="IDs básicos"):
            scope["select_basic_variables"](descriptor, invalid)


@pytest.mark.parametrize(
    ("period_type", "source_period", "canonical_period"),
    [("Ano", "2025", "2025"), ("Mês", "202501", "2025M01"), ("Trimestre", "202501", "2025T1")],
)
def test_municipio_concilia_zero_sigilo_e_recusa_codigo_sem_referencia(
    tmp_path: Path, period_type: str, source_period: str, canonical_period: str
) -> None:
    scope = runpy.run_path(
        str(Path(__file__).resolve().parents[3] / "infrastructure/scripts/carga_sidra_contratos.py")
    )
    descriptor: dict[str, Any] = {
        "Id": 10,
        "Nome": "Tabela municipal de teste",
        "Pesquisa": "Teste",
        "TipoPeriodo": period_type,
        "Periodos": [{"Codigo": source_period}],
        "Variaveis": [{"Id": 1, "Nome": "População", "Tipo": "Básica", "UnidadeMedida": "Pessoas"}],
        "NiveisTerritoriais": [{"Id": 6, "QuantidadeUnidadesAtivas": 1}],
        "Classificacoes": [
            {
                "Id": 2,
                "Nome": "Sexo",
                "Categorias": [{"Id": 0, "Nome": "Total"}, {"Id": 5, "Nome": "Mulheres"}],
            }
        ],
    }
    with pytest.raises(ValueError, match="territorial"):
        integer_annual_plan(descriptor, "abc", native_calendars=True)
    assert (
        integer_annual_plan(descriptor, "abc", allowed_levels=(6,), native_calendars=True)[
            0
        ].expected_rows
        == 2
    )
    body = payload()
    for row in body[1:]:
        row.update(NC="6", NN="Município", D1C="1100205", D1N="Porto Velho", D3C=source_period)
    body[1].update(D4C="0", D4N="Total")
    raw = json.dumps(body).encode()
    source = tmp_path / "values.json"
    source.write_bytes(raw)
    sha = hashlib.sha256(raw).hexdigest()
    (tmp_path / "capture.json").write_text(json.dumps({"sha256": sha}))
    captures = [
        {
            "raw_path": str(source),
            "sha256": sha,
            "url": f"https://apisidra.ibge.gov.br/values/t/10/n6/1100205/v/1/p/{source_period}/c2/0,5",
            "retrieved_at": "2026-12-03T10:00:00+00:00",
        }
    ]
    catalog = scope["native_catalog"](descriptor)
    with pytest.raises(ValueError, match="não cobre"):
        scope["materialize"](
            descriptor, catalog, captures, tmp_path / "bad", reference_geography={"brasil:1"}
        )
    assert not (tmp_path / "bad/lakehouse").exists()
    result = scope["materialize"](
        descriptor, catalog, captures, tmp_path / "good", reference_geography={"municipio:1100205"}
    )
    assert result["rows"] == 2
    obs = pl.read_delta(tmp_path / "good/lakehouse/gold/indicator_observation")
    assert obs["geography_key"].unique().to_list() == ["municipio:1100205"]
    assert obs["period"].unique().to_list() == [canonical_period]
    assert set(obs["value_raw"].to_list()) == {"-", "X"}
    assert obs["value"].is_null().sum() == 1


def test_onda_quantitativa_preserva_captura_textual_e_reentrega_sem_nova_consulta(  # noqa: PLR0915 - um cenário de ponta a ponta
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    descriptor = {
        "Id": 1,
        "Nome": "Tabela mista de teste",
        "Pesquisa": "Teste",
        "TipoPeriodo": "Ano",
        "Periodos": [{"Codigo": 2024}],
        "Variaveis": [
            {"Id": 1, "Nome": "População", "Tipo": "Básica", "UnidadeMedida": "Pessoas"},
            {
                "Id": 2,
                "Nome": "Existência declarada",
                "Tipo": "Básica",
                "UnidadeMedida": "Unidades",
            },
        ],
        "NiveisTerritoriais": [{"Id": 1, "QuantidadeUnidadesAtivas": 1}],
        "Classificacoes": [
            {
                "Id": 2,
                "Nome": "Sexo",
                "Categorias": [{"Id": 0, "Nome": "Total"}, {"Id": 5, "Nome": "Mulheres"}],
            }
        ],
    }
    raw = json.dumps(descriptor).encode()
    sha = hashlib.sha256(raw).hexdigest()
    (tmp_path / "desc.json").write_bytes(raw)
    index = tmp_path / "data/logs/dimensionamento-sidra-20261202"
    index.mkdir(parents=True)
    (index / "indice-entradas-dimensionamento.json").write_text(
        json.dumps({"desc.json": {"sha256": sha, "bytes": len(raw)}})
    )
    cat = tmp_path / "docs/data_catalog/execucao-integral-sidra-2026-12-02"
    cat.mkdir(parents=True)
    (cat / "registro-tabelas.csv").write_text(f"tabela,sha256_descritor\n1,{sha}\n")
    write_superseded(tmp_path)
    review = tmp_path / "review.json"
    review.write_text(
        json.dumps(
            {
                "1": {
                    "descriptor_sha256": sha,
                    "notes_sha256": hashlib.sha256(b"[]").hexdigest(),
                    "basic_variables": ["1"],
                }
            }
        )
    )
    out = tmp_path / "out"
    original = out / "t1/bronze/original-texto.json"
    original.parent.mkdir(parents=True)
    original.write_text('[{"V":"SIM"}]')
    called = []

    def handler(request: httpx.Request) -> httpx.Response:
        called.append(request.url.path)
        assert "/v/1/" in request.url.path
        body = payload()
        body[1].update(D4C="0", D4N="Total")
        return httpx.Response(200, json=body)

    scope = runpy.run_path(
        str(Path(__file__).resolve().parents[3] / "infrastructure/scripts/carga_sidra_contratos.py")
    )
    main = scope["main"]
    monkeypatch.setitem(
        main.__globals__,
        "HttpClient",
        lambda policy: HttpClient(policy, transport=httpx.MockTransport(handler)),
    )
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "carga",
            "--root",
            str(tmp_path),
            "--out",
            str(out),
            "--execute",
            "--reviewed-notes",
            str(review),
        ],
    )
    main()
    candidate_file = next(out.glob("t1-vars-*/candidate.json"))
    original_candidate = candidate_file.read_bytes()

    def forbid_materialize(*_args: Any, **_kwargs: Any) -> None:
        pytest.fail("Gold completa não deve ser transformada novamente")

    monkeypatch.setitem(main.__globals__, "materialize", forbid_materialize)
    main()
    assert len(called) == 1
    assert original.read_text() == '[{"V":"SIM"}]'
    candidate = json.loads(next(out.glob("t1-vars-*/candidate.json")).read_text())
    assert candidate["rows"] == 2
    assert candidate["basic_variables"] == ["1"]
    assert candidate["table_complete"] is False
    assert candidate["downloaded_bytes"] > 0
    assert candidate_file.read_bytes() == original_candidate
    assert all(v["delta_version"] == 0 for v in candidate["versions"].values())
    before = json.loads((out / "queue.json").read_text())["1"]
    monkeypatch.setattr(sys, "argv", ["carga", "--root", str(tmp_path), "--out", str(out)])
    main()
    assert json.loads((out / "queue.json").read_text())["1"] == before
    reference = candidate["versions"]["indicator_observation"]
    commit = (
        Path(reference["uri"].removeprefix("file://")) / "_delta_log" / "00000000000000000000.json"
    )
    assert commit.exists()
    commit.unlink()
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "carga",
            "--root",
            str(tmp_path),
            "--out",
            str(out),
            "--execute",
            "--reviewed-notes",
            str(review),
        ],
    )
    main()
    assert json.loads((out / "queue.json").read_text())["1"]["state"] == "impedido_execucao"
    assert len(called) == 1


def test_ate_13_casas_cabem_com_allow_decimals_e_14_recusam() -> None:
    """O limite acompanha o tipo do valor (ADR-0053): 13 casas sem truncar."""
    assert VALUE_DTYPE.scale == MAX_DECIMALS
    base = {
        "Id": 5615,
        "TipoPeriodo": "Ano",
        "Periodos": [{"Codigo": 2015}],
        "NiveisTerritoriais": [{"Id": 1, "QuantidadeUnidadesAtivas": 1}],
        "Classificacoes": [],
    }
    for casas, aceita in [(8, True), (13, True), (14, False)]:
        desc = {
            **base,
            "Variaveis": [
                {
                    "Id": 1,
                    "Tipo": "Básica",
                    "UnidadeMedida": "%",
                    "CasasDecimaisArmazenamento": casas,
                }
            ],
        }
        if aceita:
            assert integer_annual_plan(desc, "abc", allow_decimals=True)
        else:
            with pytest.raises(ValueError, match="Precisão"):
                integer_annual_plan(desc, "abc", allow_decimals=True)


@pytest.mark.parametrize("comprimido", [False, True])
def test_materializacao_nominal_reconcilia_raw_codigo_e_contrato(
    tmp_path: Path, comprimido: bool
) -> None:
    module = runpy.run_path(
        str(Path(__file__).resolve().parents[3] / "infrastructure/scripts/carga_sidra_contratos.py")
    )
    descriptor = {
        "Id": 10,
        "Nome": "Existência",
        "Pesquisa": "Teste",
        "TipoPeriodo": "Ano",
        "Variaveis": [
            {
                "Id": 1,
                "Nome": "Existência",
                "Tipo": "Básica",
                "UnidadeMedida": "Sim/Não",
                "PermiteSomaUnidadesTerritoriais": True,
            }
        ],
        "Classificacoes": [
            {
                "Id": 2,
                "Nome": "Sexo",
                "Categorias": [{"Id": 4, "Nome": "Total"}, {"Id": 5, "Nome": "Mulheres"}],
            }
        ],
    }
    body = payload()
    body[1]["V"] = "Sim"
    body[2]["V"] = "Não"
    raw = json.dumps(body).encode()
    path = tmp_path / ("values.json.gz" if comprimido else "values.json")
    path.write_bytes(gzip.compress(raw) if comprimido else raw)
    sha = hashlib.sha256(raw).hexdigest()
    extras = {"stored_as": "gzip"} if comprimido else {}
    (tmp_path / "capture.json").write_text(json.dumps({"sha256": sha, **extras}))
    dictionaries = {"1": {"Não": 0, "Sim": 1}}
    result = module["materialize"](
        descriptor,
        module["native_catalog"](descriptor),
        [
            {
                "raw_path": str(path),
                "sha256": sha,
                "url": "https://apisidra.ibge.gov.br/values/t/10",
                "retrieved_at": "2026-12-10T00:00:00+00:00",
            }
        ],
        tmp_path / "out",
        categorical_values=dictionaries,
    )
    gold = pl.read_delta(tmp_path / "out/lakehouse/gold/indicator_observation")
    assert set(gold["value_raw"]) == {"Sim", "Não"}
    assert set(gold["value"]) == {Decimal(0), Decimal(1)}
    assert set(gold["value_status"]) == {"valid"}
    catalog = json.loads((tmp_path / "out/semantic.json").read_text())
    assert catalog["indicators"][0]["additivity"] == "non_additive"
    assert result["categorical_values"] == dictionaries
    saved = json.loads((tmp_path / "out/categorical-values.json").read_text())
    assert saved["variables"] == dictionaries
    assert saved["aggregatable"] is False


@pytest.mark.parametrize("unit", ["Pessoas", "Percentual"])
def test_celula_indisponivel_pode_omitir_ambos_os_campos_de_unidade(unit: str) -> None:
    """9856/9862: ... não informa MC/MN; preservar bytes, marcador e coordenadas."""
    partition = replace(part(), variables=(("1", unit),))
    body = payload()
    body[1].update(MC="", MN="", V="...")
    body[2].update(MC="2" if unit == "Percentual" else "45", MN=unit)
    raw = json.dumps(body).encode()
    result = validate_partition(raw, partition)
    assert result["rows"] == 2
    assert json.dumps(body).encode() == raw


@pytest.mark.parametrize(
    ("value", "code", "name", "variable"),
    [
        ("0", "", "", "1"),
        ("-", "", "", "1"),
        ("X", "", "", "1"),
        ("..", "", "", "1"),
        ("NA", "", "", "1"),
        ("...", "2", "", "1"),
        ("...", "", "Outra unidade", "1"),
        ("...", "", "", "999"),
    ],
)
def test_omissao_de_unidade_nao_libera_valor_ou_variavel_sem_contrato(
    value: str, code: str, name: str, variable: str
) -> None:
    body = payload()
    body[1].update(V=value, MC=code, MN=name, D2C=variable)
    with pytest.raises(ValueError, match="unidade diferente"):
        validate_partition(json.dumps(body).encode(), part())


def test_ausencia_de_unidade_na_bronze_segue_vazia_e_indisponivel_na_gold(tmp_path: Path) -> None:
    scope = runpy.run_path(
        str(Path(__file__).resolve().parents[3] / "infrastructure/scripts/carga_sidra_contratos.py")
    )
    descriptor = {
        "Id": 10,
        "Nome": "População",
        "Pesquisa": "Teste",
        "TipoPeriodo": "Ano",
        "Periodos": [{"Codigo": 2024}],
        "Variaveis": [
            {
                "Id": 1,
                "Nome": "População",
                "Tipo": "Básica",
                "CasasDecimaisArmazenamento": 0,
                "UnidadeMedida": "Pessoas",
            }
        ],
        "NiveisTerritoriais": [{"Id": 1, "QuantidadeUnidadesAtivas": 1}],
        "Classificacoes": [
            {
                "Id": 2,
                "Nome": "Sexo",
                "Categorias": [{"Id": 0, "Nome": "Total"}, {"Id": 5, "Nome": "Mulheres"}],
            }
        ],
    }
    body = payload()
    body[1].update(D4C="0", V="...", MC="", MN="")
    body[2].update(V="10")
    partition = replace(part(), classifications=(("2", "Sexo", ("0", "5")),))
    raw = json.dumps(body).encode()
    validate_partition(raw, partition)
    source = tmp_path / "values.json"
    source.write_bytes(raw)
    sha = hashlib.sha256(raw).hexdigest()
    (tmp_path / "capture.json").write_text(json.dumps({"sha256": sha}))
    scope["materialize"](
        descriptor,
        scope["native_catalog"](descriptor),
        [
            {
                "raw_path": str(source),
                "sha256": sha,
                "url": "https://apisidra.ibge.gov.br/values/t/10/n1/all/v/1/p/2024/c2/0,5",
                "retrieved_at": "2026-12-11T12:50:00+00:00",
            }
        ],
        tmp_path / "out",
    )
    assert source.read_bytes() == raw
    for layer, table in [("silver", "sidra_observation"), ("gold", "indicator_observation")]:
        frame = pl.read_delta(tmp_path / "out/lakehouse" / layer / table)
        unavailable = frame.filter(pl.col("value_raw") == "...")
        assert unavailable.height == 1
        assert unavailable["value"][0] is None
        assert unavailable["value_status"][0] == "not_available"
        assert unavailable["unit_name" if layer == "silver" else "unit"][0] == ""
