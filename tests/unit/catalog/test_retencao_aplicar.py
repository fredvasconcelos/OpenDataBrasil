"""Salvaguardas da lista aprovada, reconferência e diário da Gold."""

import fcntl
import hashlib
import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest
from deltalake import write_deltalake

import odb_catalog.retencao_gold as gold
from odb_catalog.retencao_aplicar import aplicar
from odb_catalog.retencao_gold import Catalogos, Referencia, RetencaoError, relatorio
from tests.contracts.delta_interop.conftest import make_frame


@pytest.fixture
def dados() -> Catalogos:
    return Catalogos(
        referencias=[
            Referencia(1, "antigo", "a", "/base/la/a", 0),
            Referencia(2, "parado", "a", "/base/la/a", 0),
            Referencia(2, "parado", "b", "/base/lb/b", 0),
        ]
    )


@pytest.fixture
def servico() -> Iterator[MagicMock]:
    with patch("odb_catalog.retencao_aplicar._servico") as abrir:
        catalogo = abrir.return_value.__enter__.return_value
        catalogo.armazenamento.return_value = None
        yield catalogo


@pytest.fixture
def opcoes(tmp_path: Path, dados: Catalogos) -> Iterator[dict[str, Any]]:
    raiz, saida = tmp_path / "gold", tmp_path / "relatorio"
    for nome in ("lb/b", "la/a"):
        write_deltalake(raiz / nome, make_frame([1]).to_arrow(), partition_by=["uf"])
    parametros: dict[str, Any] = {
        "catalogos": ["vivo", "parado"],
        "raiz_gold": raiz,
        "prefixos": [f"/base={raiz}"],
    }
    with patch("odb_catalog.retencao_gold._ler_catalogos", return_value=dados):
        relatorio(**parametros, saida=saida, conferir_sha=True)
        lista = tmp_path / "aprovados.jsonl"
        linhas = (saida / "elegiveis.jsonl").read_text().splitlines()
        lista.write_text("\n".join(reversed(linhas)) + "\n")
        yield dict(
            **parametros,
            lista=lista,
            relatorio=saida,
            aprovado_por="pessoa",
            registro=tmp_path / "diario",
            executar=True,
        )


def _linhas(caminho: Path) -> list[dict[str, Any]]:
    return [json.loads(linha) for linha in caminho.read_text().splitlines()]


@pytest.mark.parametrize("mudanca", ["mtime", "sha", "ausente", "link", "linha", "duplicata"])
def test_recusa_antes_do_primeiro_unlink(
    opcoes: dict[str, Any], servico: MagicMock, mudanca: str, tmp_path: Path
) -> None:
    raiz = opcoes["raiz_gold"]
    lista = opcoes["lista"]
    log = next((raiz / "la/a/_delta_log").glob("*.json"))
    externo = tmp_path / "externo"
    externo.write_bytes(log.read_bytes())
    match mudanca:
        case "mtime":
            os.utime(log, ns=(1, 1))
        case "sha":
            info = log.stat()
            log.write_bytes(b"X" * info.st_size)
            os.utime(log, ns=(info.st_atime_ns, info.st_mtime_ns))
        case "ausente":
            log.unlink()
        case "link":
            log.unlink()
            log.symlink_to(externo)
        case "linha":
            lista.write_text(lista.read_text() + "{}\n")
        case "duplicata":
            lista.write_text(lista.read_text() * 2)
    with pytest.raises(RetencaoError):
        aplicar(**opcoes, max_lotes=2)
    servico.marcar_disponibilidade.assert_not_called()
    assert externo.exists()
    assert len(list(raiz.rglob("*.parquet"))) == 2


@pytest.mark.parametrize("alteracao", ["vitrine", "ativo", "servido", "uri", "referencia"])
def test_recalcula_protecao_e_bloqueios(
    dados: Catalogos, opcoes: dict[str, Any], servico: MagicMock, alteracao: str
) -> None:
    if alteracao in {"vitrine", "ativo", "servido"}:
        dados.papeis["antigo"] = [alteracao]
    else:
        uri = "/desconhecida/a" if alteracao == "uri" else "/base/la/a"
        dados.referencias.append(Referencia(1, "novo", "a", uri, 0))
    with pytest.raises(RetencaoError, match=r"papel|Bloqueio|Releases"):
        aplicar(**opcoes, max_lotes=2)
    servico.marcar_disponibilidade.assert_not_called()
    assert len(list(opcoes["raiz_gold"].rglob("*.parquet"))) == 2


@pytest.mark.parametrize("papel", ["ativo", "servido"])
def test_recusa_afetado_com_papel_ausente_do_inventario(
    dados: Catalogos, opcoes: dict[str, Any], servico: MagicMock, papel: str
) -> None:
    # Exercita a última defesa de _afetados com um inventário desatualizado.
    inventario = gold._inventariar(
        opcoes["raiz_gold"], gold._prefixos(opcoes["prefixos"]), dados, set()
    )
    dados.papeis["antigo"] = [papel]
    with (
        patch.object(gold, "_inventariar", return_value=inventario),
        pytest.raises(RetencaoError, match="Release afetado ainda tem papel"),
    ):
        aplicar(**opcoes)
    servico.marcar_disponibilidade.assert_not_called()
    assert len(list(opcoes["raiz_gold"].rglob("*.parquet"))) == 2


def test_recusa_servidos_divergentes_antes_do_diario(opcoes: dict[str, Any]) -> None:
    with pytest.raises(RetencaoError, match="servidos diferentes"):
        aplicar(**opcoes, servidos=[str(uuid4())])
    assert not opcoes["registro"].exists()


def test_servidos_aceitam_caixa_e_repeticao(opcoes: dict[str, Any]) -> None:
    rid = str(uuid4())
    caminho = opcoes["relatorio"] / "resumo.json"
    resumo = json.loads(caminho.read_text())
    resumo["servidos"] = [rid]
    caminho.write_text(json.dumps(resumo))
    opcoes["executar"] = False
    assert aplicar(**opcoes, servidos=[rid.upper(), f" {rid} "])["lotes_feitos"] == 1


def test_resumo_antigo_sem_servidos(opcoes: dict[str, Any]) -> None:
    caminho = opcoes["relatorio"] / "resumo.json"
    resumo = json.loads(caminho.read_text())
    del resumo["servidos"]
    caminho.write_text(json.dumps(resumo))
    opcoes["executar"] = False
    assert aplicar(**opcoes)["lotes_feitos"] == 1


def test_trava_ocupada(tmp_path: Path, opcoes: dict[str, Any], servico: MagicMock) -> None:
    trava = tmp_path / "orquestrador.trava"
    with trava.open("wb") as arquivo:
        fcntl.flock(arquivo, fcntl.LOCK_EX)
        with pytest.raises(RetencaoError, match="Trava ocupada"):
            aplicar(**opcoes, travas=[trava])
    servico.marcar_disponibilidade.assert_not_called()


def test_recusa_registro_na_gold_e_log_de_sobra(opcoes: dict[str, Any]) -> None:
    with pytest.raises(RetencaoError, match="fora da Gold"):
        aplicar(**{**opcoes, "registro": opcoes["raiz_gold"] / "diario"})
    linha = next(item for item in _linhas(opcoes["lista"]) if "_delta_log" in item["caminho"])
    linha["classe"] = "sobra_de_versao"
    for destino in (opcoes["lista"], opcoes["relatorio"] / "elegiveis.jsonl"):
        destino.write_text(json.dumps(linha))
    with pytest.raises(RetencaoError, match="_delta_log"):
        aplicar(**opcoes)


def test_subconjunto_aviso_e_identidade_na_retomada(
    opcoes: dict[str, Any], servico: MagicMock, tmp_path: Path
) -> None:
    resumo = opcoes["relatorio"] / "resumo.json"
    resumo.write_text(json.dumps({**json.loads(resumo.read_text()), "codigo_sha256": "anterior"}))
    lista = opcoes["lista"]
    linhas = [item for item in _linhas(lista) if item["caminho"].endswith(".parquet")]
    lista.write_text("\n".join(map(json.dumps, linhas)))
    saida = aplicar(**opcoes)
    assert saida["lotes_feitos"] == saida["lotes_restantes"] == 1
    assert saida["releases_marcados"] == ["antigo"]
    servico.marcar_disponibilidade.assert_called_once()
    estado = json.loads((opcoes["registro"] / "estado.json").read_text())
    assert "codigo_sha256" in estado["avisos"][0]
    assert estado["lotes_feitos"] == [str(opcoes["raiz_gold"] / "la")]
    assert len(list(opcoes["raiz_gold"].rglob("*.json"))) == 2
    assert len(list(opcoes["raiz_gold"].rglob("*.parquet"))) == 1
    with pytest.raises(RetencaoError, match="aprovado_por"):
        aplicar(**{**opcoes, "aprovado_por": "outra"})
    outra = tmp_path / "outra"
    outra.write_bytes(lista.read_bytes())
    with pytest.raises(RetencaoError, match="lista"):
        aplicar(**{**opcoes, "lista": outra})
    lista.write_text(json.dumps(linhas[0]))
    with pytest.raises(RetencaoError, match="lista_sha256"):
        aplicar(**opcoes)


def test_dados_antes_do_log_e_catalogo_parado(opcoes: dict[str, Any], servico: MagicMock) -> None:
    raiz, registro = opcoes["raiz_gold"], opcoes["registro"]
    hashes = {
        str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in raiz.rglob("*") if p.is_file()
    }
    assert aplicar(**opcoes, max_lotes=2)["lotes_feitos"] == 2
    assert raiz.exists()
    assert not list(raiz.iterdir())
    servico.marcar_disponibilidade.assert_called_once()
    linhas = _linhas(registro / "aplicados.jsonl")
    assert {item["caminho"]: item["sha256"] for item in linhas} == hashes
    assert [Path(item["caminho"]).suffix for item in linhas] == [".parquet", ".json"] * 2
    assert [item["release_id"] for item in _linhas(registro / "nao_marcados.jsonl")] == [
        "parado"
    ] * 2


def test_reconfere_entre_lotes(
    opcoes: dict[str, Any], servico: MagicMock, dados: Catalogos
) -> None:
    def proteger(*args: object) -> None:
        dados.papeis["outro"] = ["protegido"]
        dados.referencias.append(Referencia(1, "outro", "b", "/base/lb/b", 0))

    servico.marcar_disponibilidade.side_effect = proteger
    with pytest.raises(RetencaoError, match="papel"):
        aplicar(**opcoes, max_lotes=2)
    assert not (opcoes["raiz_gold"] / "la/a").exists()
    assert (opcoes["raiz_gold"] / "lb/b").is_dir()


@pytest.mark.parametrize("apos_ultimo", [True, False])
def test_retoma_intencao_com_arquivo_presente_ou_ausente(
    opcoes: dict[str, Any], servico: MagicMock, apos_ultimo: bool
) -> None:
    registro = opcoes["registro"]
    original = os.unlink

    def interromper(nome: str, *, dir_fd: int) -> None:
        linhas = _linhas(registro / "aplicados.jsonl")
        assert linhas[-1]["estado"] == "apagando"
        if apos_ultimo:
            original(nome, dir_fd=dir_fd)
            if nome.endswith(".parquet"):
                return
        raise RuntimeError("interrupção")

    with (
        patch("os.unlink", side_effect=interromper),
        pytest.raises(RuntimeError, match="interrupção"),
    ):
        aplicar(**opcoes)
    decisao = MagicMock(papeis=[], disponibilidade="retirado")
    decisao.arquivos_removidos = servico.marcar_disponibilidade.call_args.args[-1]
    servico.armazenamento.return_value = decisao
    assert aplicar(**opcoes)["lotes_feitos"] == 1
    servico.marcar_disponibilidade.assert_called_once()
    assert not (opcoes["raiz_gold"] / "la/a").exists()
    linhas = _linhas(registro / "aplicados.jsonl")
    assert len(linhas) == 2
    assert all(item["estado"] == "apagado" for item in linhas)
    assert len(_linhas(registro / "nao_marcados.jsonl")) == 1


def test_preserva_retirada_preexistente(opcoes: dict[str, Any], servico: MagicMock) -> None:
    servico.armazenamento.return_value = MagicMock(
        papeis=[], disponibilidade="retirado", arquivos_removidos={"registro": "outra retirada"}
    )
    assert aplicar(**opcoes)["releases_marcados"] == []
    servico.marcar_disponibilidade.assert_not_called()


def test_lote_por_pasta_com_varias_tabelas(tmp_path: Path, servico: MagicMock) -> None:
    """Um inventário por lote; cada release soma só os arquivos das tabelas que cita."""
    raiz, saida = tmp_path / "gold", tmp_path / "relatorio"
    for nome in ("lote/a", "lote/b"):
        write_deltalake(raiz / nome, make_frame([1]).to_arrow(), partition_by=["uf"])
    dados = Catalogos(
        referencias=[
            Referencia(1, "ra", "a", "/base/lote/a", 0),
            Referencia(1, "rb", "b", "/base/lote/b", 0),
        ]
    )
    parametros: dict[str, Any] = {
        "catalogos": ["vivo"],
        "raiz_gold": raiz,
        "prefixos": [f"/base={raiz}"],
    }
    with patch("odb_catalog.retencao_gold._ler_catalogos", return_value=dados):
        relatorio(**parametros, saida=saida)
        original = gold._inventariar
        with patch.object(gold, "_inventariar", side_effect=original) as inventariar:
            saida_aplicar = aplicar(
                **parametros,
                lista=saida / "elegiveis.jsonl",
                relatorio=saida,
                aprovado_por="pessoa",
                registro=tmp_path / "diario",
                executar=True,
                max_lotes=5,
            )
    assert saida_aplicar["lotes_feitos"] == 1
    assert inventariar.call_count == 1
    assert sorted(saida_aplicar["releases_marcados"]) == ["ra", "rb"]
    por_release = {c.args[0]: c.args[-1] for c in servico.marcar_disponibilidade.call_args_list}
    assert por_release["ra"]["contagem"] == por_release["rb"]["contagem"] == 2
    assert not (raiz / "lote").exists()
    assert raiz.is_dir()
