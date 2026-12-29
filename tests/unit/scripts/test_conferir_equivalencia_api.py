"""Exercita a comparação de respostas e os relatórios sem rede."""

import csv
import importlib.util
import json
from pathlib import Path
from typing import Any

import pytest

CAMINHO = (
    Path(__file__).resolve().parents[3] / "infrastructure/scripts/conferir_equivalencia_api.py"
)
SPEC = importlib.util.spec_from_file_location("conferir_equivalencia_api", CAMINHO)
assert SPEC is not None
assert SPEC.loader is not None
script = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(script)


def test_normaliza_apenas_versoes_da_proveniencia() -> None:
    corpo: dict[str, Any] = {
        "provenance": {
            "release_id": "anterior",
            "tables": [{"table_id": "dim_breakdown", "delta_version": 1}],
            "derived": False,
            "truncated": False,
        },
        "period": "2025",
        "values": [{"status": "observed", "value": 7}, {"value": None, "status": "suppressed"}],
        "source": {"release_id": "preservado", "delta_version": 4},
    }
    esperado = (
        b'{"period":"2025","provenance":{"derived":false,"tables":[{"table_id":"dim_breakdown"}],'
        b'"truncated":false},"source":{"delta_version":4,"release_id":"preservado"},'
        b'"values":[{"status":"observed","value":7},{"status":"suppressed","value":null}]}'
    )
    assert script.normalizar(corpo) == esperado
    assert corpo["provenance"]["tables"][0]["delta_version"] == 1


@pytest.mark.parametrize(
    ("status", "corpo", "resultado"),
    [
        (200, {"values": [1, 2], "provenance": {"release_id": "novo"}}, "igual"),
        (200, {"values": [1, 3], "provenance": {"release_id": "novo"}}, "diferente"),
        (200, {"values": [2, 1], "provenance": {"release_id": "novo"}}, "diferente"),
        (200, None, "erro"),
        (503, None, "erro"),
    ],
)
def test_compara_hashes_e_status(status: int, corpo: dict[str, Any] | None, resultado: str) -> None:
    antes = script.Resposta(200, 30, {"provenance": {"release_id": "antigo"}, "values": [1, 2]})
    depois = script.Resposta(status, 20, corpo)
    comparacao = script.comparar(antes, depois)
    assert comparacao["resultado"] == resultado
    assert comparacao["ms_antes"] == "30.000"
    assert comparacao["status_depois"] == status
    assert len(comparacao["sha256_antes"]) == 64


def test_dois_erros_http_iguais_continuam_sendo_erro() -> None:
    indisponivel = script.Resposta(503, 20, erro="HTTP 503")
    assert script.comparar(indisponivel, indisponivel)["resultado"] == "erro"


@pytest.mark.parametrize(("diferenca_no_pivot", "codigo"), [(False, 0), (True, 1)])
def test_compara_as_rotas_com_os_mesmos_parametros_e_grava_relatorios(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, diferenca_no_pivot: bool, codigo: int
) -> None:
    ficha = {
        "levels": ["brasil", "uf", "regiao"],
        "map_levels": ["uf", "regiao"],
        "periods": ["2024", "2025"],
        "periods_by_level": {"regiao": ["2024", "2025"], "uf": ["2023", "2024"]},
        "dimensions": [
            {"classification_id": "t10c1", "levels": ["brasil"]},
            {"classification_id": "t10c2", "levels": ["uf", "brasil"]},
        ],
    }
    kpi = "/kpis/sidra_t10_v1_m23"
    antes, depois = "http://antes/api/v1", "http://depois/api/v1"
    chamadas = []

    def consultar(base: str, caminho: str) -> Any:
        chamadas.append((base, caminho))
        if caminho == kpi:
            return script.Resposta(200, 10, ficha)
        alterado = diferenca_no_pivot and base == depois and "/pivot?" in caminho
        return script.Resposta(200, 20, {"valor": int(alterado)})

    monkeypatch.setattr(script, "consultar", consultar)
    arquivo = tmp_path / "kpis.txt"
    arquivo.write_text("sidra_t10_v1_m23\n", encoding="utf-8")
    saida = tmp_path / "saida"
    assert (
        script.main(
            ["--antes", antes, "--depois", depois, "--kpis", str(arquivo), "--saida", str(saida)]
        )
        == codigo
    )
    caminhos = [
        kpi,
        f"{kpi}/map?level=regiao&period=2025",
        f"{kpi}/series?geography=brasil%3A1",
        f"{kpi}/pivot?level=regiao&rows=territorio&cols=periodo&periods=2025",
        f"{kpi}/detail?geography=uf%3A35&dimensions=t10c2&period=2024",
    ]
    assert chamadas == [(base, caminho) for caminho in caminhos for base in (antes, depois)]
    with (saida / "consultas.csv").open(newline="", encoding="utf-8") as arquivo_csv:
        linhas = list(csv.DictReader(arquivo_csv))
    assert [linha["caminho"] for linha in linhas] == caminhos
    assert linhas[3]["resultado"] == ("diferente" if diferenca_no_pivot else "igual")
    resumo = json.loads((saida / "resumo.json").read_text(encoding="utf-8"))
    assert (resumo["kpis"], resumo["consultas"], resumo["diferente"]) == (1, 5, codigo)


def test_omite_detalhe_sem_dimensao_publicada_na_uf() -> None:
    ficha = {
        "levels": ["brasil", "uf"],
        "map_levels": ["uf"],
        "periods": ["2025"],
        "periods_by_level": {"uf": ["2025"]},
        "dimensions": [{"classification_id": "t10c1", "levels": ["brasil"]}],
    }
    assert "detail" not in script.consultas_da_ficha(ficha)
