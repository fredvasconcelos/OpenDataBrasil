"""Classificação física e salvaguardas do relatório de retenção."""

import fcntl
import json
import os
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from deltalake import write_deltalake
from sqlalchemy import Engine

from odb_catalog import PostgresAdvisoryLock, PublicationService, TableVersion
from odb_catalog.migrate import downgrade, upgrade
from odb_catalog.retencao_gold import Catalogos, Referencia, RetencaoError, relatorio
from odb_lakehouse import DeltaReader
from tests.contracts.delta_interop.conftest import make_frame
from tests.integration import conftest

# Mantém o isolamento e a preparação de odb_test usados na suíte de integração.
pg_settings = conftest.pg_settings
owner_engine = conftest.owner_engine
banco = conftest.engine


def _tabela(pasta: Path) -> set[Path]:
    write_deltalake(pasta, make_frame([1]).to_arrow())
    return {p for p in pasta.rglob("*") if p.is_file()}


def _linhas(saida: Path, nome: str) -> list[dict[str, Any]]:
    return [json.loads(linha) for linha in (saida / nome).read_text().splitlines()]


def _coletar(tmp_path: Path, dados: Catalogos, *travas: Path) -> Path:
    raiz = tmp_path / "gold"
    saida = tmp_path / "saida"
    with patch("odb_catalog.retencao_gold._ler_catalogos", return_value=dados):
        relatorio(
            catalogos=["vivo"],
            raiz_gold=raiz,
            prefixos=[f"file:///base={tmp_path / 'externa'}", f"file:///base/gold={raiz}"],
            saida=saida,
            travas=travas,
        )
    return saida


def test_aposentada_inteira_e_sem_referencia_separada(tmp_path: Path) -> None:
    raiz = tmp_path / "gold"
    arquivos = _tabela(raiz / "antiga")
    outra = raiz / "nova"
    _tabela(outra)
    dados = Catalogos(referencias=[Referencia(2, "aposentado", "t", "file:///base/gold/antiga", 0)])
    saida = _coletar(tmp_path, dados)
    linhas = _linhas(saida, "elegiveis.jsonl")
    assert {Path(linha["caminho"]) for linha in linhas} == arquivos
    assert all(linha["classe"] == "tabela_aposentada" for linha in linhas)
    assert all("sha256" not in linha for linha in linhas)
    assert [linha["tabela"] for linha in _linhas(saida, "sem_referencia.jsonl")] == [str(outra)]
    resumo = json.loads((saida / "resumo.json").read_text())
    assert resumo["bytes_por_classe"]["tabela_aposentada"] == sum(
        p.stat().st_size for p in arquivos
    )


@pytest.mark.parametrize("papel", [True, False])
def test_bloqueia_homonimas_de_uri_desconhecida(tmp_path: Path, papel: bool) -> None:
    raiz = tmp_path / "gold"
    nomes = ["a/fato", "b/fato", "b/outra"]
    for nome in nomes:
        _tabela(raiz / nome)
    dados = Catalogos(
        papeis={"incerto": ["vitrine"]} if papel else {},
        referencias=[Referencia(1, "antigo", nome, f"/base/gold/{nome}", 0) for nome in nomes]
        + [Referencia(2, "incerto", "fato", "file:///base2/gold/a/fato", 0)],
    )
    saida = _coletar(tmp_path, dados)
    assert {linha["prefixo"] for linha in _linhas(saida, "bloqueios.jsonl")} == {
        str(raiz / nome) for nome in nomes[:2]
    }
    assert {linha["tabela"] for linha in _linhas(saida, "elegiveis.jsonl")} == {
        str(raiz / "b/outra")
    }


@pytest.mark.parametrize("uri", ["file:///work/incerta", "file:///base/gold/%2E%2E/fato"])
def test_sem_prefixo_seguro_bloqueia_raiz(tmp_path: Path, uri: str) -> None:
    raiz = tmp_path / "gold"
    _tabela(raiz / "fato")
    dados = Catalogos(
        referencias=[
            Referencia(1, "antigo", "fato", "/base/gold/fato", 0),
            Referencia(2, "incerto", "outra", uri, 0),
        ]
    )
    saida = _coletar(tmp_path, dados)
    assert not _linhas(saida, "elegiveis.jsonl")
    assert _linhas(saida, "bloqueios.jsonl")[0]["prefixo"] == str(raiz)


def test_versao_indisponivel_bloqueia_tabela(tmp_path: Path) -> None:
    _tabela(tmp_path / "gold/fato")
    dados = Catalogos(
        papeis={"vivo": ["insercao"]},
        referencias=[Referencia(1, "vivo", "fato", "/base/gold/fato", 42)],
    )
    saida = _coletar(tmp_path, dados)
    assert not _linhas(saida, "elegiveis.jsonl")
    assert _linhas(saida, "bloqueios.jsonl")[0]["delta_version"] == 42


def test_le_versao_externa_sem_criar_diretorio_ausente(tmp_path: Path) -> None:
    _tabela(tmp_path / "gold/fato")
    _tabela(tmp_path / "externa/outra")
    dados = Catalogos(
        papeis={"vivo": ["vitrine"]},
        referencias=[
            Referencia(1, "vivo", "outra", "/base/outra", 0),
            Referencia(2, "vivo", "ausente", "/base/ausente", 0),
        ],
    )
    saida = _coletar(tmp_path, dados)
    assert not (tmp_path / "externa/ausente").exists()
    assert not _linhas(saida, "elegiveis.jsonl")
    assert [linha["prefixo"] for linha in _linhas(saida, "bloqueios.jsonl")] == [
        str(tmp_path / "externa/ausente")
    ]


@pytest.mark.parametrize("externa", [True, False])
def test_flock_do_orquestrador_bloqueia_sem_alterar_arquivo(tmp_path: Path, externa: bool) -> None:
    raiz = tmp_path / "gold"
    _tabela(raiz / "fato")
    trava = (tmp_path if externa else raiz) / "e7.trava"
    trava.write_bytes(b"teste")
    antes = trava.stat().st_mtime_ns
    dados = Catalogos(referencias=[Referencia(1, "antigo", "fato", "/base/gold/fato", 0)])
    with trava.open("rb") as arquivo:
        fcntl.flock(arquivo, fcntl.LOCK_EX | fcntl.LOCK_NB)
        saida = _coletar(tmp_path, dados, *([trava] if externa else []))
    assert not _linhas(saida, "elegiveis.jsonl")
    assert _linhas(saida, "bloqueios.jsonl")[0]["motivo"] == "orquestrador_em_execucao"
    assert trava.read_bytes() == b"teste"
    assert trava.stat().st_mtime_ns == antes


@pytest.mark.integration
@pytest.mark.skipif(
    os.environ.get("ODB_PG_DATABASE") != "odb_test",
    reason="Requer PostgreSQL temporário com ODB_PG_DATABASE=odb_test.",
)
def test_catalogo_temporario_com_papeis_e_trava_de_escrita(tmp_path: Path, banco: Engine) -> None:
    url = banco.url.render_as_string(hide_password=False)
    raiz = tmp_path / "gold"
    _tabela(raiz / "fato")
    _tabela(raiz / "antiga")
    prefixo = "file:///teste/gold"

    def executar(nome: str) -> Path:
        saida = tmp_path / nome
        relatorio(
            catalogos=[url],
            raiz_gold=raiz,
            prefixos=[f"{prefixo}={raiz}", f"file:///escritor/gold={raiz}"],
            saida=saida,
        )
        return saida

    downgrade(url, "0006")
    try:
        with pytest.raises(RetencaoError, match="0007"):
            executar("recusado")
        assert not (tmp_path / "recusado").exists()
    finally:
        upgrade(url)
    servico = PublicationService(banco, DeltaReader(), actor="teste")
    fato = TableVersion("fato", f"{prefixo}/fato", 0, "v1")
    antiga = TableVersion("antiga", f"{prefixo}/antiga", 0, "v1")
    rid = servico.create_draft("teste", "v1", [fato])
    servico.definir_papel(rid, "protegido", "teste", "teste")
    servico.create_draft("teste", "v1", [antiga])
    with PostgresAdvisoryLock(banco).hold("file:///escritor/gold/antiga"):
        travado = executar("travado")
    assert not _linhas(travado, "elegiveis.jsonl")
    assert _linhas(travado, "bloqueios.jsonl")[0]["motivo"] == "escrita_delta"
    livre = executar("livre")
    assert not _linhas(livre, "bloqueios.jsonl")
    assert {linha["tabela"] for linha in _linhas(livre, "elegiveis.jsonl")} == {
        str(raiz / "antiga")
    }
    assert json.loads((livre / "protegidos.json").read_text())[0]["release_id"] == rid
    assert "@" not in json.loads((livre / "resumo.json").read_text())["catalogos"][0]
