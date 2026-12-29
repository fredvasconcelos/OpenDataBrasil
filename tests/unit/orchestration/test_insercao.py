"""Perfil de inserção (host): argumentos da E7 e guardas sem Docker."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from odb_orchestration.checks import AvisosConhecidos
from odb_orchestration.model import ContratoError
from odb_orchestration.profiles import insercao
from odb_orchestration.runner import Orquestrador


def _ctx(tmp_path: Path) -> insercao.Contexto:
    parametros = {
        "rotulo": "o3l001",
        "release_base": "428d9652-73a4-4c0f-959c-e219a69ee944",
        "mapear_base": "file:///c8=/base",
        "pares_anteriores": "/ops/p",
        "catalogo_base": "/ops/n",
        "series_unificadas": "/ops/s.json",
        "acrescimo_series": "/ops/a",
        "contas_release": "c",
        "decisoes_percentuais_base": "/ops/d.json",
    }
    orq = Orquestrador(
        tmp_path,
        "t",
        "insercao",
        parametros,
        avisos=AvisosConhecidos({}),
        trava=tmp_path / "t.lock",
    )
    orq.contexto.saidas["preparar_remessa"] = {"release_id": "r" * 36}
    return orq.contexto


def test_argumentos_da_e7_sao_da_insercao_real(tmp_path: Path) -> None:
    texto = " ".join(insercao._argumentos_e7(_ctx(tmp_path)))
    assert "--raiz-permanente /lakehouse/gold/integrado" in texto
    assert "--mapear file:///c8=/base" in texto
    assert "--evidencias-referencia" not in texto
    assert "--ate" not in texto
    assert f"--release-remessa {'r' * 36}" in texto
    assert "--decisoes-percentuais-base /ops/d.json" in texto


def test_argumentos_da_e7_repassam_opcoes_do_layout(tmp_path: Path) -> None:
    ctx = _ctx(tmp_path)
    ctx.parametros.update(
        manter_layout=False,
        ordenar_recortes=True,
        layout_target_size=1024,
        layout_max_spill_size=2048,
    )
    argumentos = insercao._argumentos_e7(ctx)
    assert "--sem-manter-layout" in argumentos
    assert "--ordenar-recortes" in argumentos
    assert "--layout-target-size 1024" in argumentos
    assert "--layout-max-spill-size 2048" in argumentos


def test_uri_fora_da_pasta_da_insercao_e_recusada(tmp_path: Path) -> None:
    ctx = _ctx(tmp_path)
    assert insercao._local(ctx, "file:///insercao/captura/t1/x") == tmp_path / "captura/t1/x"
    with pytest.raises(ContratoError):
        insercao._local(ctx, "file:///lakehouse/gold/x")


def test_so_remove_conteiner_proprio() -> None:
    with pytest.raises(ContratoError):
        insercao._remover("odb-sinesp-p6-postgres")


def test_decisoes_da_e7_sobem_para_o_lote(tmp_path: Path) -> None:
    pedidos: list[dict[str, Any]] = []
    ctx = SimpleNamespace(
        pasta=tmp_path, pedir_decisao=lambda m, **k: pedidos.append({"mensagem": m, **k})
    )
    estado = {
        "decisoes": {
            "portal": [
                {
                    "mensagem": "% separado",
                    "tabela": "1734",
                    "evidencia": "/insercao/e7/portal/prova-percentuais.json",
                }
            ]
        }
    }
    insercao._repassar_decisoes(ctx, estado)  # type: ignore[arg-type]
    assert pedidos == [
        {
            "mensagem": "E7 `portal`: % separado",
            "tabela": "1734",
            "evidencia": str(tmp_path / "e7/portal/prova-percentuais.json"),
        }
    ]
