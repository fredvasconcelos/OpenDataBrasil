"""Integridade e preservação dos bytes originais das capturas SIDRA."""

import gzip
import hashlib
import json
from pathlib import Path

import pytest

from odb_ingestion.corpo import (
    CorpoAmbiguoError,
    CorpoAusenteError,
    CorpoDivergenteError,
    abrir_corpo,
    caminho_corpo,
    corpo_existe,
)

ORIGINAL = '[  {"V": "1.2300", "Nome": "São Paulo"} ]\r\n'.encode()
SHA = hashlib.sha256(ORIGINAL).hexdigest()


def _manifesto(pasta: Path, **campos: str) -> None:
    (pasta / "capture.json").write_text(json.dumps({"sha256": SHA, **campos}))


def test_original_preserva_bytes_e_exige_manifesto(tmp_path: Path) -> None:
    caminho = tmp_path / "values.json"
    caminho.write_bytes(ORIGINAL)
    assert corpo_existe(tmp_path)
    assert caminho_corpo(tmp_path) == caminho
    with pytest.raises(FileNotFoundError, match=r"capture\.json"):
        abrir_corpo(tmp_path)
    _manifesto(tmp_path)
    assert abrir_corpo(tmp_path) == ORIGINAL


@pytest.mark.parametrize("conferir_armazenado", [True, False])
def test_gzip_devolve_original_sem_criar_copia(tmp_path: Path, conferir_armazenado: bool) -> None:
    caminho = tmp_path / "values.json.gz"
    dados = gzip.compress(ORIGINAL)
    caminho.write_bytes(dados)
    extras = {"stored_sha256": hashlib.sha256(dados).hexdigest()} if conferir_armazenado else {}
    _manifesto(tmp_path, stored_as="gzip", **extras)
    assert corpo_existe(tmp_path)
    assert caminho_corpo(tmp_path) == caminho
    assert abrir_corpo(tmp_path) == ORIGINAL
    assert not (tmp_path / "values.json").exists()
    assert caminho.read_bytes() == dados


def test_confere_sha_armazenado_antes_de_descompactar(tmp_path: Path) -> None:
    caminho = tmp_path / "values.json.gz"
    invalido = b"gzip invalido"
    caminho.write_bytes(invalido)
    _manifesto(tmp_path, stored_as="gzip", stored_sha256="0" * 64)
    with pytest.raises(CorpoDivergenteError) as erro:
        abrir_corpo(tmp_path)
    assert str(caminho) in str(erro.value)
    assert "0" * 64 in str(erro.value)
    assert hashlib.sha256(invalido).hexdigest() in str(erro.value)


@pytest.mark.parametrize("comprimido", [True, False])
def test_recusa_corpo_alterado_mesmo_com_sha_fisico_valido(
    tmp_path: Path, comprimido: bool
) -> None:
    alterado = ORIGINAL.rstrip()
    if comprimido:
        caminho = tmp_path / "values.json.gz"
        dados = gzip.compress(alterado)
        _manifesto(tmp_path, stored_as="gzip", stored_sha256=hashlib.sha256(dados).hexdigest())
    else:
        caminho = tmp_path / "values.json"
        dados = alterado
        _manifesto(tmp_path)
    caminho.write_bytes(dados)
    with pytest.raises(CorpoDivergenteError) as erro:
        abrir_corpo(tmp_path)
    assert str(caminho) in str(erro.value)
    assert SHA in str(erro.value)
    assert hashlib.sha256(alterado).hexdigest() in str(erro.value)


@pytest.mark.parametrize("dados", [b"invalido", gzip.compress(ORIGINAL)[:-5]])
def test_recusa_gzip_ilegivel_ou_truncado(tmp_path: Path, dados: bytes) -> None:
    (tmp_path / "values.json.gz").write_bytes(dados)
    _manifesto(tmp_path, stored_as="gzip")
    with pytest.raises(CorpoDivergenteError, match="gzip inválido"):
        abrir_corpo(tmp_path)


def test_recusa_corpos_simultaneos(tmp_path: Path) -> None:
    _manifesto(tmp_path, stored_as="gzip")
    (tmp_path / "values.json").write_bytes(ORIGINAL)
    (tmp_path / "values.json.gz").write_bytes(gzip.compress(ORIGINAL))
    with pytest.raises(CorpoAmbiguoError):
        caminho_corpo(tmp_path)
    with pytest.raises(CorpoAmbiguoError):
        abrir_corpo(tmp_path)


def test_corpo_ausente(tmp_path: Path) -> None:
    _manifesto(tmp_path)
    assert not corpo_existe(tmp_path)
    with pytest.raises(CorpoAusenteError):
        caminho_corpo(tmp_path)
    with pytest.raises(CorpoAusenteError):
        abrir_corpo(tmp_path)


@pytest.mark.parametrize("comprimido", [True, False])
def test_nao_substitui_formato_declarado_por_outro(tmp_path: Path, comprimido: bool) -> None:
    if comprimido:
        (tmp_path / "values.json.gz").write_bytes(gzip.compress(ORIGINAL))
        _manifesto(tmp_path)
    else:
        (tmp_path / "values.json").write_bytes(ORIGINAL)
        _manifesto(tmp_path, stored_as="gzip")
    with pytest.raises(CorpoAusenteError):
        abrir_corpo(tmp_path)


def test_corpo_grande_preserva_todos_os_blocos(tmp_path: Path) -> None:
    original = b'["' + b"0123456789" * 1_000_000 + b'"]\n'
    (tmp_path / "values.json.gz").write_bytes(gzip.compress(original))
    _manifesto(tmp_path, sha256=hashlib.sha256(original).hexdigest(), stored_as="gzip")
    assert abrir_corpo(tmp_path) == original
