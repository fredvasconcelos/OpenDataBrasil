"""Testes do backup da Bronze em outro meio (ADR-0070, B5)."""

import hashlib
from pathlib import Path

import pytest

from odb_ingestion.bronze_backup import (
    ArquivoMudouError,
    BackupInvalidoError,
    comparar_esperados,
    conferir_conjunto,
    gravar_conjunto,
    ler_manifesto,
    listar_arquivos,
    restaurar_prefixo,
)


def _origem(tmp_path: Path) -> Path:
    raiz = tmp_path / "bronze"
    (raiz / "ibge-sidra-integral" / "t1" / "a").mkdir(parents=True)
    (raiz / "ibge-sidra-integral" / "t1" / "a" / "values.json.gz").write_bytes(b"x" * 3000)
    (raiz / "ibge-sidra-integral" / "t1" / "a" / "capture.json").write_text("{}")
    (raiz / "cgu-arquivos").mkdir()
    (raiz / "cgu-arquivos" / "execucao.zip").write_bytes(bytes(range(256)) * 20)
    return raiz


def _sha(caminho: Path) -> str:
    return hashlib.sha256(caminho.read_bytes()).hexdigest()


def test_ensaio_mede_sem_gravar(tmp_path: Path) -> None:
    entradas = listar_arquivos({"bronze": _origem(tmp_path)})
    destino = tmp_path / "externo"
    destino.mkdir()
    relatorio = gravar_conjunto(entradas, destino, nome="b5")
    assert relatorio.arquivos == 3
    assert relatorio.bytes == 3000 + 2 + 5120
    assert not relatorio.executado
    assert list(destino.iterdir()) == []


def test_grava_e_confere_com_varias_fatias(tmp_path: Path) -> None:
    origem = _origem(tmp_path)
    entradas = listar_arquivos({"bronze": origem})
    destino = tmp_path / "externo"
    destino.mkdir()
    relatorio = gravar_conjunto(entradas, destino, nome="b5", executar=True, fatia_bytes=4000)
    assert relatorio.fatias == 2
    conjunto = destino / "b5"
    assert sorted(p.name for p in conjunto.iterdir()) == [
        "SHA256SUMS",
        "fatia-0001.tar",
        "fatia-0002.tar",
        "manifesto.jsonl",
        "resumo.json",
    ]
    manifesto = ler_manifesto(conjunto)
    gz = "bronze/ibge-sidra-integral/t1/a/values.json.gz"
    assert manifesto[gz]["sha256"] == _sha(origem / "ibge-sidra-integral/t1/a/values.json.gz")
    conferencia = conferir_conjunto(conjunto)
    assert conferencia.ok
    assert conferencia.conferidos == 3


def test_nao_sobrescreve_conjunto(tmp_path: Path) -> None:
    entradas = listar_arquivos({"bronze": _origem(tmp_path)})
    destino = tmp_path / "externo"
    destino.mkdir()
    gravar_conjunto(entradas, destino, nome="b5", executar=True)
    with pytest.raises(BackupInvalidoError, match="já existe"):
        gravar_conjunto(entradas, destino, nome="b5", executar=True)
    (destino / "b6.parcial").mkdir()
    with pytest.raises(BackupInvalidoError, match="já existe"):
        gravar_conjunto(entradas, destino, nome="b6", executar=True)


def test_incluir_filtra_pelo_nome(tmp_path: Path) -> None:
    entradas = listar_arquivos({"logs": _origem(tmp_path)}, incluir=["capture.json", "*.zip"])
    assert [e.nome for e in entradas] == [
        "logs/cgu-arquivos/execucao.zip",
        "logs/ibge-sidra-integral/t1/a/capture.json",
    ]


def test_recusa_link_simbolico(tmp_path: Path) -> None:
    origem = _origem(tmp_path)
    (origem / "atalho").symlink_to(origem / "cgu-arquivos")
    with pytest.raises(BackupInvalidoError, match="Link simbólico"):
        listar_arquivos({"bronze": origem})


def test_detecta_arquivo_alterado_depois_da_listagem(tmp_path: Path) -> None:
    origem = _origem(tmp_path)
    entradas = listar_arquivos({"bronze": origem})
    with (origem / "cgu-arquivos" / "execucao.zip").open("ab") as arquivo:
        arquivo.write(b"mais")
    destino = tmp_path / "externo"
    destino.mkdir()
    with pytest.raises(ArquivoMudouError):
        gravar_conjunto(entradas, destino, nome="b5", executar=True)
    assert not (destino / "b5").exists()
    assert not (destino / "b5.parcial").exists()


def test_conferencia_detecta_byte_corrompido(tmp_path: Path) -> None:
    entradas = listar_arquivos({"bronze": _origem(tmp_path)})
    destino = tmp_path / "externo"
    destino.mkdir()
    gravar_conjunto(entradas, destino, nome="b5", executar=True)
    fatia = destino / "b5" / "fatia-0001.tar"
    dados = bytearray(fatia.read_bytes())
    posicao = dados.index(b"x" * 100) + 50
    dados[posicao] = ord("y")
    fatia.write_bytes(bytes(dados))
    conferencia = conferir_conjunto(destino / "b5")
    assert not conferencia.ok
    assert conferencia.divergentes == ["bronze/ibge-sidra-integral/t1/a/values.json.gz"]
    assert conferencia.fatias_divergentes == ["fatia-0001.tar"]


def test_conferencia_detecta_manifesto_alterado(tmp_path: Path) -> None:
    entradas = listar_arquivos({"bronze": _origem(tmp_path)})
    destino = tmp_path / "externo"
    destino.mkdir()
    gravar_conjunto(entradas, destino, nome="b5", executar=True)
    manifesto = destino / "b5" / "manifesto.jsonl"
    linhas = manifesto.read_text().splitlines()
    manifesto.write_text("\n".join(linhas[:-1]) + "\n")
    conferencia = conferir_conjunto(destino / "b5")
    assert not conferencia.ok
    assert "manifesto.jsonl" in conferencia.fatias_divergentes
    assert conferencia.inesperados


def test_restaura_prefixo_com_sha(tmp_path: Path) -> None:
    origem = _origem(tmp_path)
    destino = tmp_path / "externo"
    destino.mkdir()
    gravar_conjunto(
        listar_arquivos({"bronze": origem}), destino, nome="b5", executar=True, fatia_bytes=4000
    )
    alvo = tmp_path / "restaurado"
    relatorio = restaurar_prefixo(destino / "b5", prefixo="bronze/ibge-sidra-integral/", alvo=alvo)
    assert relatorio.arquivos == 2
    restaurado = alvo / "bronze/ibge-sidra-integral/t1/a/values.json.gz"
    assert (
        restaurado.read_bytes() == (origem / "ibge-sidra-integral/t1/a/values.json.gz").read_bytes()
    )
    assert not (alvo / "bronze" / "cgu-arquivos").exists()
    with pytest.raises(BackupInvalidoError, match="vazio"):
        restaurar_prefixo(destino / "b5", prefixo="bronze/", alvo=alvo)
    with pytest.raises(BackupInvalidoError, match="Nenhum arquivo"):
        restaurar_prefixo(destino / "b5", prefixo="nada/", alvo=tmp_path / "outro")


def test_compara_com_esperados_de_fora(tmp_path: Path) -> None:
    origem = _origem(tmp_path)
    destino = tmp_path / "externo"
    destino.mkdir()
    gravar_conjunto(listar_arquivos({"bronze": origem}), destino, nome="b5", executar=True)
    zip_sha = _sha(origem / "cgu-arquivos" / "execucao.zip")
    resultado = comparar_esperados(
        destino / "b5",
        [
            ("bronze/cgu-arquivos/execucao.zip", zip_sha),
            ("bronze/ibge-sidra-integral/t1/a/capture.json", "0" * 64),
            ("bronze/faltou.zip", zip_sha),
        ],
    )
    assert resultado == {
        "ausentes": ["bronze/faltou.zip"],
        "divergentes": ["bronze/ibge-sidra-integral/t1/a/capture.json"],
    }


def test_nomes_de_conjunto_e_rotulos_invalidos(tmp_path: Path) -> None:
    origem = _origem(tmp_path)
    with pytest.raises(BackupInvalidoError):
        listar_arquivos({"a/b": origem})
    with pytest.raises(BackupInvalidoError):
        gravar_conjunto([], tmp_path, nome="../fora")
    with pytest.raises(BackupInvalidoError):
        gravar_conjunto([], tmp_path, nome="x.parcial")


def test_registra_links_sem_seguir(tmp_path: Path) -> None:
    origem = _origem(tmp_path)
    (origem / "atalho").symlink_to("cgu-arquivos")
    (origem / "cgu-arquivos" / "apelido.zip").symlink_to("execucao.zip")
    links: list[dict[str, str]] = []
    entradas = listar_arquivos({"logs": origem}, links=links)
    assert links == [
        {"nome": "logs/atalho", "alvo": "cgu-arquivos"},
        {"nome": "logs/cgu-arquivos/apelido.zip", "alvo": "execucao.zip"},
    ]
    assert len(entradas) == 3
    destino = tmp_path / "externo"
    destino.mkdir()
    relatorio = gravar_conjunto(entradas, destino, nome="b5", executar=True, links=links)
    assert relatorio.links == 2
    conjunto = destino / "b5"
    assert "links.jsonl" in (conjunto / "SHA256SUMS").read_text()
    assert conferir_conjunto(conjunto).ok
    (conjunto / "links.jsonl").write_text("")
    assert "links.jsonl" in conferir_conjunto(conjunto).fatias_divergentes


def test_excluir_tira_pastas_pelo_nome(tmp_path: Path) -> None:
    origem = _origem(tmp_path)
    (origem / "cgu-arquivos-2").mkdir()
    (origem / "cgu-arquivos-2" / "b.zip").write_bytes(b"b")
    entradas = listar_arquivos({"logs": origem}, excluir=["logs/cgu-arquivos/"])
    assert [e.nome for e in entradas] == [
        "logs/cgu-arquivos-2/b.zip",
        "logs/ibge-sidra-integral/t1/a/capture.json",
        "logs/ibge-sidra-integral/t1/a/values.json.gz",
    ]
