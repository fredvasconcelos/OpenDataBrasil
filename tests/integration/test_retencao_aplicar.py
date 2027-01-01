"""Aplicação da retenção com PostgreSQL temporário, migração 0007 e Delta real."""

import json
import os
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from deltalake import DeltaTable, write_deltalake
from sqlalchemy import Engine, text

from odb_catalog import PostgresAdvisoryLock, PublicationService, TableVersion
from odb_catalog.retencao_aplicar import aplicar
from odb_catalog.retencao_gold import RetencaoError, relatorio
from odb_lakehouse import DeltaReader
from tests.contracts.delta_interop.conftest import make_frame

pytestmark = pytest.mark.integration


def _eventos(engine: Engine, rid: str) -> list[dict[str, Any]]:
    with engine.connect() as conn:
        return list(
            conn.scalars(
                text(
                    "SELECT detail FROM publication.release_event WHERE release_id = :rid "
                    "AND detail->>'disponibilidade' = 'retirado' ORDER BY event_id"
                ),
                {"rid": rid},
            )
        )


def test_aplica_em_duas_chamadas_e_retoma_sem_repetir_eventos(
    tmp_path: Path, engine: Engine
) -> None:
    raiz, registro = tmp_path / "gold", tmp_path / "registro"
    antiga, fato = raiz / "la" / "antiga", raiz / "lb" / "fato"
    for i in range(4):
        write_deltalake(fato, make_frame([i]).to_arrow(), mode="overwrite")
    write_deltalake(antiga, make_frame([4]).to_arrow())
    servico = PublicationService(engine, DeltaReader(), actor="teste")
    titular = servico.create_draft("teste", "v1", [TableVersion("fato", fato.as_uri(), 1, "v1")])
    servico.definir_papel(titular, "vitrine", "teste", "teste")
    rid = servico.create_draft(
        "teste",
        "v3",
        [
            TableVersion("fato", fato.as_uri(), 3, "v1"),
            TableVersion("antiga", antiga.as_uri(), 0, "v1"),
        ],
    )
    saida = tmp_path / "saida"
    opcoes: dict[str, Any] = {
        "catalogos": [engine.url.render_as_string(hide_password=False)],
        "prefixos": [f"{raiz}={raiz}"],
        "raiz_gold": raiz,
    }
    resumo = relatorio(**opcoes, saida=saida)
    opcoes.update(
        lista=saida / "elegiveis.jsonl",
        relatorio=saida,
        registro=registro,
        aprovado_por="mantenedor",
    )
    anterior = servico.get(rid)
    antes = {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in raiz.rglob("*") if p.is_file()}
    assert aplicar(**opcoes, max_lotes=2)["bytes_apagados"] == 0
    assert servico.get(rid) == anterior
    assert not _eventos(engine, rid)
    assert antes == {
        p: (p.stat().st_mtime_ns, p.read_bytes()) for p in raiz.rglob("*") if p.is_file()
    }
    with (
        PostgresAdvisoryLock(engine).hold(antiga.as_uri()),
        pytest.raises(RetencaoError, match="Bloqueio"),
    ):
        aplicar(**opcoes, executar=True)
    assert servico.armazenamento(rid) is None
    _interromper_apos_unlink(engine, servico, rid, opcoes)
    assert json.loads((registro / "aplicados.jsonl").read_text())["estado"] == "apagando"
    primeiro = aplicar(**opcoes, executar=True, max_lotes=1)
    assert primeiro["lotes_feitos"] == primeiro["lotes_restantes"] == 1
    assert not antiga.exists()
    assert len(_eventos(engine, rid)) == 1
    assert DeltaTable(fato, version=3).to_pyarrow_table()["obs_id"].to_pylist() == [3]
    segundo = aplicar(**opcoes, executar=True)
    assert segundo["lotes_restantes"] == 0
    assert segundo["releases_marcados"] == [rid]
    assert aplicar(**opcoes, executar=True)["lotes_feitos"] == 0
    assert DeltaTable(fato, version=1).to_pyarrow_table()["obs_id"].to_pylist() == [1]
    assert servico.papeis_do_release(titular) == ["vitrine"]
    registro_final = servico.armazenamento(rid)
    assert registro_final
    assert registro_final.disponibilidade == "retirado"
    assert registro_final.decidido_por == "mantenedor"
    assert servico.get(rid).status == anterior.status
    inventario = registro_final.arquivos_removidos
    assert inventario["contagem"] == resumo["arquivos_elegiveis"]
    assert inventario["bytes"] == resumo["bytes_elegiveis"]
    assert len(inventario["inventario_sha256"]) == 64
    assert inventario["registro"] == str(registro)
    _conferir_eventos(engine, rid, titular, inventario, registro)


def _conferir_eventos(
    engine: Engine, rid: str, titular: str, inventario: dict[str, Any], registro: Path
) -> None:
    eventos = _eventos(engine, rid)
    assert len(eventos) == 2
    assert eventos[-1]["arquivos_removidos"] == inventario
    assert not _eventos(engine, titular)
    linhas = [json.loads(item) for item in (registro / "aplicados.jsonl").read_text().splitlines()]
    assert len(linhas) == inventario["contagem"]
    assert all(
        item["estado"] == "apagado" and not Path(item["caminho"]).exists() for item in linhas
    )


def _interromper_apos_unlink(
    engine: Engine, servico: PublicationService, rid: str, opcoes: dict[str, Any]
) -> None:
    original = os.unlink

    def interromper(nome: str, *, dir_fd: int) -> None:
        decisao = servico.armazenamento(rid)
        assert decisao
        assert decisao.disponibilidade == "retirado"
        assert len(_eventos(engine, rid)) == 1
        original(nome, dir_fd=dir_fd)
        raise RuntimeError("interrupção")

    with (
        patch("os.unlink", side_effect=interromper),
        pytest.raises(RuntimeError, match="interrupção"),
    ):
        aplicar(**opcoes, executar=True)


@pytest.mark.parametrize("ativar", [False, True])
def test_novo_titular_em_tabela_ja_protegida_cancela_o_lote(
    tmp_path: Path, engine: Engine, ativar: bool
) -> None:
    raiz = tmp_path / "gold"
    fato, saida = raiz / "fato", tmp_path / "relatorio"
    servico = PublicationService(engine, DeltaReader(), actor="teste")
    releases = []
    for i in range(2):
        write_deltalake(fato, make_frame([i]).to_arrow(), mode="overwrite")
        versao = TableVersion("fato", fato.as_uri(), i, "v1")
        releases.append(servico.create_draft("teste", "v1", [versao]))
    servico.definir_papel(releases[0], "vitrine", "teste", "teste")
    opcoes: dict[str, Any] = {
        "catalogos": [engine.url.render_as_string(hide_password=False)],
        "prefixos": [f"{raiz}={raiz}"],
        "raiz_gold": raiz,
    }
    relatorio(**opcoes, saida=saida)
    lista = saida / "elegiveis.jsonl"
    sobra = Path(json.loads(lista.read_text())["caminho"])
    if ativar:
        servico.validate(releases[1])
        servico.activate(releases[1])
        assert not servico.papeis_do_release(releases[1])
    else:
        servico.definir_papel(releases[1], "insercao", "teste", "teste")
    with pytest.raises(RetencaoError, match="papel novo"):
        aplicar(
            **opcoes,
            lista=lista,
            relatorio=saida,
            registro=tmp_path / "registro",
            aprovado_por="mantenedor",
            executar=True,
        )
    assert sobra.exists()
    assert not _eventos(engine, releases[1])
