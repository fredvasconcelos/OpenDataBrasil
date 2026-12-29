"""Manutenção física do E7 com commits e versões Delta locais."""

from __future__ import annotations

import json
from pathlib import Path

import deltalake as dl
import polars as pl
import pytest

from odb_orchestration.checks import AvisosConhecidos
from odb_orchestration.delta_log import acoes_do_commit, arquivos_ativos
from odb_orchestration.model import ContratoError
from odb_orchestration.profiles import reproducao
from odb_orchestration.profiles.reproducao import OBS, REC
from odb_orchestration.runner import Etapa, Orquestrador


@pytest.fixture
def remessa(tmp_path: Path) -> Orquestrador:
    manifesto_base = tmp_path / "manifesto-base.json"
    manifesto_remessa = tmp_path / "manifesto-remessa.json"
    orq = Orquestrador(
        tmp_path,
        "layout-teste",
        "reproducao",
        {"manifesto_base": str(manifesto_base), "manifesto_remessa": str(manifesto_remessa)},
        avisos=AvisosConhecidos({}),
        trava=tmp_path / "layout.lock",
    )
    ctx = orq.contexto
    obs = tmp_path / "integrado" / OBS
    rec = tmp_path / "integrado" / REC
    obs_remessa = tmp_path / "remessa" / OBS
    rec_remessa = tmp_path / "remessa" / REC
    for caminho, datasets, chaves, modo in (
        (obs, ["fora", "comum"], ["k1", "k1"], "error"),
        (obs, ["fora"], ["k2"], "append"),
        (obs_remessa, ["novo", "comum"], ["k3", "k3"], "error"),
        (obs_remessa, ["novo"], ["k4"], "append"),
    ):
        pl.DataFrame({"dataset_id": datasets, "chave": chaves}).write_delta(
            caminho, mode=modo, delta_write_options={"partition_by": ["dataset_id"]}
        )
    pl.DataFrame({"breakdown_key": ["k2", "k1"]}).write_delta(rec)
    pl.DataFrame({"breakdown_key": ["k4", "k3"]}).write_delta(rec_remessa)
    manifesto_base.write_text("[]")
    manifesto_remessa.write_text(
        json.dumps(
            [
                {"table_id": OBS, "uri": obs_remessa.as_uri(), "version": 1},
                {"table_id": REC, "uri": rec_remessa.as_uri(), "version": 0},
            ]
        )
    )
    ctx.saidas["consolidar"] = {OBS: {"versao": 1, "linhas": 3}, REC: {"versao": 0, "linhas": 2}}
    return orq


@pytest.fixture
def apos_append(remessa: Orquestrador, monkeypatch: pytest.MonkeyPatch) -> Orquestrador:
    ctx = remessa.contexto
    monkeypatch.setitem(reproducao.CHAVES, OBS, ["dataset_id", "chave"])
    ctx.saidas["acrescentar_observacoes"] = reproducao.acrescentar_observacoes(ctx)
    ctx.saidas["acrescentar_recortes"] = reproducao.acrescentar_recortes(ctx)
    ctx.saidas["unir_dimensoes"] = {n: {"versao": 0} for n in reproducao.PEQUENAS}
    ctx.saidas["promover_fatos"] = {}
    ctx.parametros["ordenar_recortes"] = True
    return remessa


def _layout() -> Etapa:
    return next(e for e in reproducao.etapas() if e.id == "manter_layout")


def test_layout_preserva_dados_e_manifesto_fixa_saida(apos_append: Orquestrador) -> None:
    ctx = apos_append.contexto
    etapas = reproducao.etapas()
    i = etapas.index(_layout())
    assert etapas[i + 1].id == "montar_manifesto"
    estado = apos_append.executar(etapas[i : i + 2])
    assert estado["parou_em"] is None
    assert all(c["resultado"] == "pass" for c in estado["checagens"])
    manifesto = ctx.saidas["montar_manifesto"]
    tabelas = json.loads(Path(manifesto["manifesto"]).read_text())
    fixadas = {t["table_id"]: t["version"] for t in tabelas}
    for nome, entrada in ((OBS, 2), (REC, 1)):
        r = ctx.saidas["manter_layout"][nome]
        caminho = ctx.pasta / "integrado" / nome
        assert r["versao_entrada"] == entrada
        assert r["versao_saida"] == fixadas[nome] == manifesto["versoes"][nome] == entrada + 1
        assert r["arquivos_depois"] < r["arquivos_antes"]
        assert r["bytes_antes"] > 0
        assert r["bytes_depois"] > 0
        assert r["segundos"] >= 0
        assert dl.DeltaTable(caminho, entrada).protocol() == dl.DeltaTable(caminho).protocol()
        antes = pl.read_delta(caminho, version=entrada)
        depois = pl.read_delta(caminho, version=r["versao_saida"])
        assert antes.sort(antes.columns).equals(depois.sort(depois.columns))
        acoes = acoes_do_commit(caminho, r["versao_saida"])
        info = next(a["commitInfo"] for a in acoes if "commitInfo" in a)
        assert info["operation"] == "OPTIMIZE"
        assert info[reproducao.MARCA_LAYOUT]
        assert {k for a in acoes for k in a} == {"add", "remove", "commitInfo"}
        mudancas = [v for a in acoes for k, v in a.items() if k != "commitInfo"]
        assert all(v["dataChange"] is False for v in mudancas)

    obs = ctx.pasta / "integrado" / OBS
    antes_obs = arquivos_ativos(obs, 2)
    depois_obs = arquivos_ativos(obs, 3)
    assert {p: a for p, a in antes_obs.items() if a.particao["dataset_id"] == "fora"} == {
        p: a for p, a in depois_obs.items() if a.particao["dataset_id"] == "fora"
    }
    assert len([a for a in depois_obs.values() if a.particao["dataset_id"] == "comum"]) == 1


def test_layout_retoma_commit_apos_interrupcao(
    apos_append: Orquestrador, monkeypatch: pytest.MonkeyPatch
) -> None:
    otimizar = dl.table.TableOptimizer.compact

    def interromper(*_args, **_kwargs):
        raise RuntimeError("interrupção entre as tabelas")

    monkeypatch.setattr(dl.table.TableOptimizer, "compact", interromper)
    assert apos_append.executar([_layout()])["parou_em"] == "manter_layout"
    raiz = apos_append.contexto.pasta / "integrado"
    assert dl.DeltaTable(raiz / REC).version() == 2
    assert dl.DeltaTable(raiz / OBS).version() == 2

    def duplicar(*_args, **_kwargs):
        pytest.fail("a retomada deve reaproveitar o z-order já registrado no log Delta")

    monkeypatch.setattr(dl.table.TableOptimizer, "compact", otimizar)
    monkeypatch.setattr(dl.table.TableOptimizer, "z_order", duplicar)
    assert apos_append.executar([_layout()])["parou_em"] is None
    assert dl.DeltaTable(raiz / REC).version() == 2
    assert dl.DeltaTable(raiz / OBS).version() == 3


@pytest.mark.parametrize("habilitada", [False, True])
def test_layout_sem_commit_no_fato(apos_append: Orquestrador, habilitada: bool) -> None:
    ctx = apos_append.contexto
    ctx.parametros["manter_layout"] = habilitada
    if habilitada:
        prova = ctx.saidas["acrescentar_observacoes"]["prova"]
        prova.update(particoes_novas=[], particoes_comuns=[])
    assert apos_append.executar([_layout()])["parou_em"] is None
    saidas = ctx.saidas["manter_layout"]
    raiz = ctx.pasta / "integrado"
    assert dl.DeltaTable(raiz / OBS).version() == saidas[OBS]["versao_saida"] == 2
    assert dl.DeltaTable(raiz / REC).version() == saidas[REC]["versao_saida"] == 1 + habilitada


def test_layout_recusa_optimize_de_outra_execucao(apos_append: Orquestrador) -> None:
    ctx = apos_append.contexto
    rec = ctx.pasta / "integrado" / REC
    dl.DeltaTable(rec).optimize.z_order(["breakdown_key"])
    with pytest.raises(ContratoError, match="não é um OPTIMIZE desta etapa"):
        reproducao.manter_layout(ctx)
    assert dl.DeltaTable(rec).version() == 2


def test_layout_sem_ordenar_recortes_so_compacta_o_fato(apos_append: Orquestrador) -> None:
    ctx = apos_append.contexto
    ctx.parametros["ordenar_recortes"] = False
    assert apos_append.executar([_layout()])["parou_em"] is None
    saidas = ctx.saidas["manter_layout"]
    raiz = ctx.pasta / "integrado"
    assert dl.DeltaTable(raiz / REC).version() == saidas[REC]["versao_saida"] == 1
    assert saidas[REC]["versao_entrada"] == 1
    assert dl.DeltaTable(raiz / OBS).version() == saidas[OBS]["versao_saida"] == 3
