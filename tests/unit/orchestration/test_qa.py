"""E9: casos congelados, compose da revisão, seleção do navegador e comparação."""

from __future__ import annotations

import io
import json
import zipfile
from decimal import Decimal
from pathlib import Path
from typing import Any

import polars as pl
import pytest

from odb_api import exports
from odb_api.kpis import Observation
from odb_api.schemas import ExportFormat, Provenance, TableVersionOut
from odb_orchestration import qa_http
from odb_orchestration.checks import AvisosConhecidos
from odb_orchestration.model import DadoError
from odb_orchestration.profiles import qa
from odb_orchestration.runner import Contexto
from odb_orchestration.store import EstadoExecucao

NOSSO = "11111111-1111-4111-8111-111111111111"
DELES = "22222222-2222-4222-8222-222222222222"


def _ctx(tmp_path: Path, etapa: str, **parametros: Any) -> Contexto:
    pasta = tmp_path / "qa"
    pasta.mkdir(parents=True, exist_ok=True)
    ctx = Contexto(
        pasta, "qa-1", parametros, EstadoExecucao(pasta, "qa-1", "qa"), AvisosConhecidos({})
    )
    ctx.etapa_atual = etapa
    return ctx


def _resultados(ctx: Contexto) -> dict[str, str]:
    return {c["id"]: c["resultado"] for c in ctx.estado.dados["checagens"]}


def _pacote(tmp_path: Path) -> Path:
    pasta = tmp_path / "execucao-pacote"
    pasta.mkdir()
    estado = {
        "estado": "concluida",
        "checagens": [],
        "etapas": {
            "registrar_release": {"saidas": {"release_id": NOSSO, "status": "validated"}},
            "conferir_pacote": {"saidas": {}},
        },
    }
    (pasta / "estado.json").write_text(json.dumps(estado))
    return pasta


def _candidata(raiz: Path, *, linhas_extras: int = 0) -> Path:
    """Candidata mínima: uma classificação com total publicado e dois recortes."""
    pasta = raiz / "candidatas" / "t1"
    obs = pl.DataFrame(
        {
            "indicator_id": ["sidra_t1_v9"] * (3 + linhas_extras),
            "level_id": ["brasil"] * (3 + linhas_extras),
            "geography_key": ["brasil:1"] * (3 + linhas_extras),
            "period": ["2021", "2022", "2022"] + ["2020"] * linhas_extras,
            "breakdown_key": ["b0", "b0", "b1"] + [f"x{i}" for i in range(linhas_extras)],
            "value": [Decimal("1.5"), Decimal("2"), Decimal("3.25")] + [Decimal(0)] * linhas_extras,
            "value_status": ["ok"] * (3 + linhas_extras),
        },
        schema_overrides={"value": pl.Decimal(38, 13)},
    )
    recortes = pl.DataFrame(
        {
            "breakdown_key": ["b0", "b1"],
            "category_keys": [["c1:0"], ["c1:2"]],
            "non_total_count": [0, 1],
        }
    )
    obs.write_delta(str(pasta / "obs"))
    recortes.write_delta(str(pasta / "rec"))
    candidata = {
        "state": "gold_isolada_reconciliada",
        "table": "1",
        "rows": obs.height,
        "versions": {
            "indicator_observation": {"uri": "file:///work/candidatas/t1/obs", "delta_version": 0},
            "dim_breakdown": {"uri": "file:///work/candidatas/t1/rec", "delta_version": 0},
        },
    }
    semantica = {
        "classifications": [{"id": "c1", "total": "0", "total_published": True}],
        "facts": [{"id": "f", "classifications": ["c1"]}],
        "indicators": [
            {"id": "sidra_t1_v9", "fact": "f", "unit": "Pessoas"},
            {"id": "sidra_t1_v8", "fact": "f", "unit": "Pessoas"},
        ],
    }
    (pasta / "candidate.json").write_text(json.dumps(candidata))
    (pasta / "semantic.json").write_text(json.dumps(semantica))
    lista = raiz / "candidatas.json"
    lista.write_text(json.dumps(["/work/candidatas/t1/candidate.json"]))
    portal = raiz / "portal.json"
    kpis = [{"indicator": "sidra_t1_v9"}]
    portal.write_text(json.dumps({"themes": [{"subthemes": [{"kpis": kpis}]}]}))
    return raiz


def test_preparar_casos_recorte_do_periodo_mais_recente(tmp_path: Path) -> None:
    raiz = _candidata(tmp_path / "work")
    ctx = _ctx(
        tmp_path,
        "preparar_casos",
        rotulo="r1",
        candidatas=str(raiz / "candidatas.json"),
        portal_remessa=str(raiz / "portal.json"),
        mapear=[f"file:///work={raiz}"],
    )
    saidas = qa.preparar_casos(ctx)
    assert saidas == {"casos": 1, "linhas": 2, "tabelas": 1, "indicadores": 1}
    (caso,) = json.loads((ctx.pasta / "cases.json").read_text())
    assert caso["name"] == "sidra_t1_v9-brasil"
    assert caso["periods"] == ["2022"]
    assert caso["categories"] == ["c1:2"]
    assert caso["dimensions"] == ["c1"]
    assert caso["total_keys"] == ["c1:0"]
    esperado = pl.read_parquet(ctx.pasta / "expected" / "sidra_t1_v9-brasil.parquet")
    # O total publicado entra no recorte; a chave do total sai da lista de categorias.
    assert sorted(esperado["category_keys"].to_list()) == [[], ["c1:2"]]
    prova = json.loads((ctx.pasta / "preparacao.json").read_text())
    assert prova["rows"] == 3
    assert prova["indicators"] == 1
    assert _resultados(ctx) == {"qa.casos.unicos": "pass"}


def test_preparar_casos_recusa_candidata_nao_reconciliada(tmp_path: Path) -> None:
    raiz = _candidata(tmp_path / "work")
    arquivo = raiz / "candidatas" / "t1" / "candidate.json"
    dados = json.loads(arquivo.read_text())
    arquivo.write_text(json.dumps({**dados, "state": "capturada"}))
    ctx = _ctx(
        tmp_path,
        "preparar_casos",
        rotulo="r1",
        candidatas=str(raiz / "candidatas.json"),
        portal_remessa=str(raiz / "portal.json"),
        mapear=[f"file:///work={raiz}"],
    )
    with pytest.raises(DadoError, match="não reconciliada"):
        qa.preparar_casos(ctx)


def test_compose_publica_so_a_revisao_em_localhost(tmp_path: Path) -> None:
    ctx = _ctx(
        tmp_path,
        "subir_revisao",
        execucao_pacote=str(_pacote(tmp_path)),
        codigo_pacote="/codigo",
        raiz_gold="/raiz",
        unidades="/u.toml",
        portal_curado="/pc",
        panorama_curado="/pn.toml",
        contas_release="contas",
        pg_host="pg",
        rede_catalogo="rede-pg",
        release_referencia=DELES,
        portal_referencia="/pr",
        catalogo_publicado="/cat",
        imagem_worker="odb:x",
        imagem_portal="portal:x",
    )
    compose = qa.compose_revisao(ctx)
    api, ref, portal = (compose["services"][s] for s in ("api", "api-referencia", "portal"))
    assert api["ports"] == ["127.0.0.1:8020:8000"]
    assert portal["ports"] == ["127.0.0.1:3020:3000"]
    assert "ports" not in ref
    assert api["environment"]["ODB_REVIEW_RELEASE_ID"] == NOSSO
    assert ref["environment"]["ODB_REVIEW_RELEASE_ID"] == DELES
    # Senha só pelo env-file; nenhum volume gravável.
    assert api["environment"]["ODB_PG_PASSWORD"].startswith("${ODB_READER_PASSWORD")
    for servico in (api, ref, portal):
        assert all(v["read_only"] for v in servico["volumes"])
    subcaminhos = {v["volume"]["subpath"] for v in api["volumes"] if "volume" in v}
    assert subcaminhos == set(qa.OFICIAIS)
    assert any(v["target"] == "/app/configs/catalog/unidades.toml" for v in api["volumes"])
    assert not any(v["target"].endswith("unidades.toml") for v in ref["volumes"])


def test_selecao_do_navegador_um_caso_por_tabela_e_nivel() -> None:
    casos = [
        {"name": n, "table": t, "level": nivel}
        for n, t, nivel in [
            ("a", "1", "uf"),
            ("b", "1", "uf"),
            ("c", "1", "brasil"),
            ("d", "2", "uf"),
        ]
    ]
    selecao = qa.selecionar_acrescimos(casos)
    assert [c["name"] for c in selecao] == ["a", "c", "d"]
    assert [c["width"] for c in selecao] == [1440, 1920, 390]
    assert [c["scheme"] for c in selecao] == ["light", "dark", "light"]


def test_normalizar_tira_instantes_e_troca_o_release() -> None:
    referencia = {
        "release_id": DELES,
        "started_at": "ontem",
        "cases": [{"title": f"Release {DELES[:8]}", "generated_at": "x"}],
    }
    nosso = {
        "release_id": NOSSO,
        "started_at": "hoje",
        "cases": [{"title": f"Release {NOSSO[:8]}"}],
    }
    trocas = {DELES: NOSSO, DELES[:8]: NOSSO[:8]}
    assert qa.normalizar(referencia, trocas) == qa.normalizar(nosso, {})


def test_tuplas_ignora_total_e_usa_valor_exato() -> None:
    caso = {"dimensions": ["c1", "c2"], "total_keys": ["c1:0", "c2:0"]}
    linhas = [
        {
            "geography_key": "brasil:1",
            "periodo": "2022",
            "c1_category_key": "c1:2",
            "c2_category_key": "c2:0",
            "value_exact": "3.25",
            "status": "ok",
        },
        {"geography_key": "brasil:1", "periodo": "2022", "value_exact": "", "status": "na"},
    ]
    assert qa._tuplas(linhas, caso) == [
        ("brasil:1", "2022", [], None, "na"),
        ("brasil:1", "2022", ["c1:2"], "3.25", "ok"),
    ]


def test_exigir_nao_depende_de_assert() -> None:
    qa_http._exigir(True, "ok")
    with pytest.raises(qa_http.FalhaQAError, match="caso x"):
        qa_http._exigir(False, "caso x")


CASO = {
    "name": "sidra_t1_v9-brasil",
    "kpi_id": "sidra_t1_v9",
    "table": "1",
    "level": "brasil",
    "unit": "Pessoas",
    "periods": ["2022"],
    "dimensions": ["c1"],
    "categories": ["c1:2"],
    "total_keys": ["c1:0"],
    "rows": 2,
}


def _exportado(formato: ExportFormat, *, release: str = NOSSO) -> bytes:
    """Pacote ZIP real (ADR-0068), montado pelas mesmas funções da API."""
    dados = exports.frame(
        [
            Observation("brasil:1", "Brasil", "2022", (chave,), valor, "valid", source="1")
            for chave, valor in (("c1:0", Decimal("2")), ("c1:2", Decimal("3.25")))
        ],
        dims=["c1"],
        labels={"c1": "Sexo"},
        category_names={"c1:0": "Total", "c1:2": "Mulheres"},
        ufs={},
        unit="Pessoas",
    )
    meta = exports.metadata(
        kpi={"kpi_id": CASO["kpi_id"], "label": "Pessoas"},
        indicator={
            "indicator_id": CASO["kpi_id"],
            "unit": "Pessoas",
            "source_table_id": "1",
            "source_variable_id": "9",
        },
        dataset=None,
        filters={
            **{k: CASO[k] for k in ("level", "periods", "dimensions", "categories")},
            "correction": None,
        },
        provenance=Provenance(
            release_id=release,
            tables=[TableVersionOut(table_id="indicator_observation", delta_version=4)],
        ),
        rows=dados.height,
        data=dados,
        labels={"c1": "Sexo"},
    )
    return exports.render_pacote(dados, meta, formato, pedido={"format": formato})


def _baixar(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, release: str = NOSSO
) -> dict[str, Any]:
    """``qa_http.baixar`` contra uma API que devolve pacotes reais."""
    ficha = {
        "indicator_id": CASO["kpi_id"],
        "unit": "Pessoas",
        "value_encoding": None,
        "category_shares": False,
        "dimensions": [],
        "source": {"source_table_id": "1"},
        "periods": ["2022"],
        "levels": ["brasil"],
    }
    respostas = {"health": {"release_id": NOSSO}, "api/v1/kpis/sidra_t1_v9": ficha}
    monkeypatch.setattr(qa_http, "_get", lambda _api, rota, **_kw: respostas[rota])
    monkeypatch.setattr(
        qa_http, "_post", lambda _api, _rota, corpo: _exportado(corpo["format"], release=release)
    )
    tmp_path.mkdir(parents=True, exist_ok=True)
    (tmp_path / "cases.json").write_text(json.dumps([CASO]))
    return qa_http.baixar("http://api", tmp_path, NOSSO)


def test_exportacoes_em_zip_reconciliadas_nos_quatro_formatos(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pacote = _pacote(tmp_path)
    estado = json.loads((pacote / "estado.json").read_text())
    estado["etapas"]["montar_manifesto"] = {"saidas": {"versoes": {"indicator_observation": 4}}}
    (pacote / "estado.json").write_text(json.dumps(estado))
    ctx = _ctx(tmp_path, "reconciliar", execucao_pacote=str(pacote))
    prova = _baixar(ctx.pasta, monkeypatch)
    assert prova["state"] == "downloads_conferidos"
    (ctx.pasta / "resultado.json").write_text(json.dumps(prova))
    pasta = ctx.pasta / "exportacoes" / str(CASO["name"])
    assert {f.name for f in pasta.iterdir()} == {"json.zip", "csv.zip", "parquet.zip", "xlsx.zip"}
    (ctx.pasta / "expected").mkdir()
    pl.DataFrame(
        {
            "geography_key": ["brasil:1", "brasil:1"],
            "period": ["2022", "2022"],
            "category_keys": [[], ["c1:2"]],
            "value": [Decimal("2"), Decimal("3.25")],
            "value_status": ["valid", "valid"],
        },
        schema_overrides={"value": pl.Decimal(38, 13), "category_keys": pl.List(pl.String)},
    ).write_parquet(ctx.pasta / "expected" / f"{CASO['name']}.parquet")
    assert qa.reconciliar(ctx) == {"casos": 1, "linhas_por_formato": 2}
    assert qa.auditar_metadados(ctx) == {"arquivos": 4}
    assert _resultados(ctx) == {
        "qa.reconciliacao.coordenadas": "pass",
        "qa.metadados.recorte": "pass",
    }


def test_baixar_recusa_pacote_de_outro_release(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(qa_http.FalhaQAError, match=r"sidra_t1_v9-brasil.*json"):
        _baixar(tmp_path / "qa", monkeypatch, release=DELES)


def _gravar_exportacoes(pasta: Path, release: str) -> Path:
    pasta.mkdir()
    formatos: tuple[ExportFormat, ...] = ("json", "csv", "parquet", "xlsx")
    for formato in formatos:
        (pasta / f"{formato}.zip").write_bytes(_exportado(formato, release=release))
    return pasta


def test_comparacao_com_a_referencia_ignora_so_o_que_e_da_execucao(tmp_path: Path) -> None:
    nosso = qa._metadados(_gravar_exportacoes(tmp_path / "nosso", NOSSO))
    deles = qa._metadados(_gravar_exportacoes(tmp_path / "deles", DELES))
    trocas = {DELES: NOSSO, DELES[:8]: NOSSO[:8]}
    referencia = qa.normalizar(deles, trocas, qa.SO_DA_EXPORTACAO)
    assert referencia == qa.normalizar(nosso, {}, qa.SO_DA_EXPORTACAO)
    nosso["csv"]["filtros"]["level"] = "uf"
    assert referencia != qa.normalizar(nosso, {}, qa.SO_DA_EXPORTACAO)


def test_copias_dos_metadados_divergentes_sao_recusadas(tmp_path: Path) -> None:
    pasta = _gravar_exportacoes(tmp_path / "caso", NOSSO)
    for formato, mensagem in (("parquet", "rodapé do Parquet"), ("xlsx", "aba proveniencia")):
        original = (pasta / f"{formato}.zip").read_bytes()
        with zipfile.ZipFile(io.BytesIO(original)) as z:
            membros = {n: z.read(n) for n in z.namelist()}
        membros["metadados.json"] = membros["metadados.json"].replace(
            NOSSO.encode(), DELES.encode()
        )
        with zipfile.ZipFile(pasta / f"{formato}.zip", "w") as z:
            for nome, conteudo in membros.items():
                z.writestr(nome, conteudo)
        with pytest.raises(DadoError, match=mensagem):
            qa._metadados(pasta)
        (pasta / f"{formato}.zip").write_bytes(original)
    assert set(qa._metadados(pasta)) == set(qa.FORMATOS)


def test_exportacao_no_layout_antigo_tem_erro_claro(tmp_path: Path) -> None:
    (tmp_path / "dados.zip").write_bytes(b"")
    with pytest.raises(DadoError, match=r"antes do contrato odb-export/2\.0\.0"):
        qa._linhas(tmp_path)
