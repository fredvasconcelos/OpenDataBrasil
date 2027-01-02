"""Testes da compressão da Bronze curada e conferência do volume (ADR-0070, B4)."""

import gzip
import hashlib
import json
import stat
from pathlib import Path

import pytest

from odb_ingestion.bronze_compressao import (
    CompressaoInvalidaError,
    comprimir_lista,
    conferir_volume,
)


def _sha(dados: bytes) -> str:
    return hashlib.sha256(dados).hexdigest()


def _item(caminho: Path, dados: bytes) -> dict[str, object]:
    return {"storage_uri": caminho.as_uri(), "sha256": _sha(dados), "bytes": len(dados)}


def _gravar_lista(destino: Path, itens: list[dict[str, object]]) -> Path:
    destino.write_text("".join(json.dumps(item) + "\n" for item in itens), encoding="utf-8")
    return destino


def test_comprimir_ensaio_nao_grava_e_executar_e_idempotente(tmp_path: Path) -> None:
    raiz = tmp_path / "bronze"
    pasta = raiz / "ibge-sidra" / "ds" / "20261230t000000z-1234abcd"
    pasta.mkdir(parents=True)
    conteudo = b'[{"V": "123"}, {"V": "456"}]\n'
    arquivo = pasta / "dados.json"
    arquivo.write_bytes(conteudo)
    lista = _gravar_lista(tmp_path / "lista.jsonl", [_item(arquivo, conteudo)])
    diario = tmp_path / "diario.jsonl"

    ensaio = comprimir_lista(lista, raiz=raiz, executar=False)
    assert ensaio.ok
    assert ensaio.por_estado["ensaio"] == 1
    assert ensaio.bytes_originais == len(conteudo)
    assert ensaio.bytes_gzip == len(gzip.compress(conteudo, compresslevel=6, mtime=0))
    assert arquivo.is_file()
    assert not arquivo.with_name("dados.json.gz").exists()
    assert not diario.exists()

    execucao = comprimir_lista(lista, raiz=raiz, diario=diario, executar=True)
    gz = arquivo.with_name("dados.json.gz")
    assert execucao.ok
    assert execucao.por_estado["comprimido"] == 1
    assert not arquivo.exists()
    assert gz.is_file()
    assert stat.S_IMODE(gz.stat().st_mode) == 0o444
    assert gzip.decompress(gz.read_bytes()) == conteudo
    assert not arquivo.with_name("dados.json.gz.parcial").exists()

    # Retomar a mesma lista classifica como ja_comprimido e anexa no diário.
    retomada = comprimir_lista(lista, raiz=raiz, diario=diario, executar=True)
    assert retomada.ok
    assert retomada.por_estado["ja_comprimido"] == 1
    linhas = [json.loads(ln) for ln in diario.read_text(encoding="utf-8").splitlines()]
    assert [ln["estado"] for ln in linhas] == ["comprimido", "ja_comprimido"]
    assert all(
        set(ln)
        == {"storage_uri", "sha256", "bytes", "stored_sha256", "stored_bytes", "estado", "instante"}
        for ln in linhas
    )
    assert linhas[0]["stored_sha256"] == _sha(gz.read_bytes())
    assert linhas[0]["stored_bytes"] == gz.stat().st_size


def test_comprimir_divergente_e_ausente_nao_tocam_arquivos(tmp_path: Path) -> None:
    raiz = tmp_path / "bronze"
    raiz.mkdir()
    dados = b'[{"V": "1"}]'
    errado = raiz / "errado.json"
    errado.write_bytes(b'[{"V": "2"}]')
    ausente = raiz / "ausente.json"
    gz_errado = raiz / "gz_errado.json"
    gz_errado.with_name("gz_errado.json.gz").write_bytes(gzip.compress(b"outro"))
    lista = _gravar_lista(
        tmp_path / "lista.jsonl",
        [_item(errado, dados), _item(ausente, dados), _item(gz_errado, dados)],
    )
    diario = tmp_path / "diario.jsonl"

    relatorio = comprimir_lista(lista, raiz=raiz, diario=diario, executar=True)
    assert not relatorio.ok
    assert relatorio.por_estado["divergente"] == 2
    assert relatorio.por_estado["ausente"] == 1
    assert errado.read_bytes() == b'[{"V": "2"}]'
    assert not errado.with_name("errado.json.gz").exists()
    assert gzip.decompress(gz_errado.with_name("gz_errado.json.gz").read_bytes()) == b"outro"


def test_comprimir_com_destino_gz_existente_confere_sha(tmp_path: Path) -> None:
    raiz = tmp_path / "bronze"
    raiz.mkdir()
    conteudo = b'[{"V": "ok"}]'
    arquivo = raiz / "a.json"
    gz = raiz / "a.json.gz"
    arquivo.write_bytes(conteudo)
    gz.write_bytes(gzip.compress(conteudo, compresslevel=1, mtime=42))
    lista = _gravar_lista(tmp_path / "lista.jsonl", [_item(arquivo, conteudo)])
    diario = tmp_path / "diario.jsonl"

    relatorio = comprimir_lista(lista, raiz=raiz, diario=diario, executar=True)
    assert relatorio.ok
    assert relatorio.por_estado["comprimido"] == 1
    assert not arquivo.exists()
    assert not raiz.joinpath("a.json.gz.parcial").exists()
    assert gzip.decompress(gz.read_bytes()) == conteudo


def test_comprimir_recusa_fora_da_raiz_extensao_e_symlink(tmp_path: Path) -> None:
    raiz = tmp_path / "bronze"
    fora = tmp_path / "fora"
    raiz.mkdir()
    fora.mkdir()
    dados = b"{}"
    diario = tmp_path / "diario.jsonl"

    arq_fora = fora / "a.json"
    arq_fora.write_bytes(dados)
    lista_fora = _gravar_lista(tmp_path / "fora.jsonl", [_item(arq_fora, dados)])
    with pytest.raises(CompressaoInvalidaError, match="fora da raiz"):
        comprimir_lista(lista_fora, raiz=raiz, diario=diario, executar=True)

    arq_dbc = raiz / "a.dbc"
    arq_dbc.write_bytes(dados)
    lista_dbc = _gravar_lista(tmp_path / "dbc.jsonl", [_item(arq_dbc, dados)])
    with pytest.raises(CompressaoInvalidaError, match=r"\.json"):
        comprimir_lista(lista_dbc, raiz=raiz, diario=diario, executar=True)

    link = raiz / "link.json"
    link.symlink_to(arq_fora)
    lista_link = _gravar_lista(tmp_path / "link.jsonl", [_item(link, dados)])
    with pytest.raises(CompressaoInvalidaError, match="Link simbólico"):
        comprimir_lista(lista_link, raiz=raiz, diario=diario, executar=True)

    link_gz = raiz / "alvo.json"
    link_gz.write_bytes(dados)
    raiz.joinpath("alvo.json.gz").symlink_to(arq_fora)
    lista_link_gz = _gravar_lista(tmp_path / "link_gz.jsonl", [_item(link_gz, dados)])
    with pytest.raises(CompressaoInvalidaError, match="Link simbólico"):
        comprimir_lista(lista_link_gz, raiz=raiz, diario=diario, executar=True)


def test_comprimir_exige_diario_ao_executar_e_respeita_limite(tmp_path: Path) -> None:
    raiz = tmp_path / "bronze"
    raiz.mkdir()
    dados = b"[]"
    a, b = raiz / "a.json", raiz / "b.json"
    a.write_bytes(dados)
    b.write_bytes(dados)
    lista = _gravar_lista(tmp_path / "lista.jsonl", [_item(a, dados), _item(b, dados)])
    with pytest.raises(CompressaoInvalidaError, match="--diario"):
        comprimir_lista(lista, raiz=raiz, executar=True)

    diario = tmp_path / "diario.jsonl"
    relatorio = comprimir_lista(lista, raiz=raiz, diario=diario, executar=True, limite=1)
    assert relatorio.itens == 1
    assert not a.exists()
    assert a.with_name("a.json.gz").is_file()
    assert b.is_file()


def test_conferir_volume_aceita_original_e_gz_e_limita_exemplos(tmp_path: Path) -> None:
    raiz = tmp_path / "bronze"
    raiz.mkdir()
    orig = raiz / "a.json"
    orig.write_bytes(b"[1]")
    comp = raiz / "b.json.gz"
    comp.write_bytes(gzip.compress(b"[2]"))
    div = raiz / "c.json.gz"
    div.write_bytes(gzip.compress(b"[9]"))

    linhas = [
        f"{_sha(b'[1]')}  a.json",
        f"{_sha(b'[2]')}  b.json",
        f"{_sha(b'[3]')}  c.json",
    ]
    linhas.extend(f"{'0' * 64}  falta-{i:02d}.json" for i in range(25))
    lista = tmp_path / "checksums.txt"
    lista.write_text("\n".join(linhas) + "\n", encoding="utf-8")

    relatorio = conferir_volume(lista, raiz=raiz)
    assert not relatorio.ok
    assert relatorio.total == 28
    assert relatorio.conferidos == 2
    assert relatorio.divergentes == 1
    assert relatorio.ausentes == 25
    assert relatorio.exemplos_divergentes == ["c.json"]
    assert len(relatorio.exemplos_ausentes) == 20
