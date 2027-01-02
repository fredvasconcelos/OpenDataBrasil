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
    abrir_artefato,
    abrir_corpo,
    caminho_corpo,
    caminho_guardado,
    corpo_existe,
    tamanho_artefato,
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


def test_indice_ate_seis_niveis_preserva_as_conferencias(tmp_path: Path) -> None:
    lote = tmp_path / "lote"
    pasta = lote / "sub/outra/captura/t123/bronze/chave"
    pasta.mkdir(parents=True)
    _manifesto(pasta)
    destino = tmp_path / "pasta com espaço"
    destino.mkdir()
    comprimido = gzip.compress(ORIGINAL)
    (destino / "values.json.gz").write_bytes(comprimido)
    _manifesto(destino, stored_as="gzip", stored_sha256=hashlib.sha256(comprimido).hexdigest())
    indice = lote / "captura-localizadores.json"
    entrada = {"sha256": SHA, "destino": destino.as_uri()}
    localizadores = {"versao": 1, "particoes": {pasta.relative_to(lote).as_posix(): entrada}}
    indice.write_text(json.dumps(localizadores))
    assert abrir_corpo(pasta, sha256_esperado=SHA) == ORIGINAL
    assert caminho_corpo(pasta) == destino / "values.json.gz"
    assert not corpo_existe(pasta)
    with pytest.raises(CorpoDivergenteError):
        abrir_corpo(pasta, sha256_esperado="0" * 64)
    entrada["sha256"] = "0" * 64
    indice.write_text(json.dumps(localizadores))
    with pytest.raises(CorpoDivergenteError):
        abrir_corpo(pasta)
    (pasta / "values.json").write_bytes(ORIGINAL)
    assert abrir_corpo(pasta) == ORIGINAL


def test_indice_sem_entrada_ou_fora_do_alcance(tmp_path: Path) -> None:
    pasta = tmp_path / "lote/sub/outra/captura/t123/bronze/chave"
    pasta.mkdir(parents=True)
    _manifesto(pasta)
    (pasta.parent / "captura-localizadores.json").write_text('{"versao":1,"particoes":{}}')
    entrada = {"sha256": "0" * 64, "destino": tmp_path.as_uri()}
    (tmp_path / "captura-localizadores.json").write_text(
        json.dumps({"versao": 1, "particoes": {pasta.relative_to(tmp_path).as_posix(): entrada}})
    )
    with pytest.raises(CorpoAusenteError):
        abrir_corpo(pasta)


def test_abrir_e_tamanho_artefato_original_gz_e_ambos(tmp_path: Path) -> None:
    caminho = tmp_path / "dados.json"
    gz = tmp_path / "dados.json.gz"

    with pytest.raises(CorpoAusenteError):
        caminho_guardado(caminho)
    with pytest.raises(CorpoAusenteError):
        abrir_artefato(caminho, sha256_esperado=SHA)
    with pytest.raises(CorpoAusenteError):
        tamanho_artefato(caminho)

    # Só o .gz, sem manifesto.
    gz.write_bytes(gzip.compress(ORIGINAL))
    assert caminho_guardado(caminho) == gz
    assert abrir_artefato(caminho, sha256_esperado=SHA) == ORIGINAL
    assert tamanho_artefato(caminho) == len(ORIGINAL)

    # Com os dois presentes (janela da compressão), prioriza o original.
    caminho.write_bytes(ORIGINAL)
    gz.write_bytes(b"nao usado")
    assert caminho_guardado(caminho) == caminho
    assert abrir_artefato(caminho, sha256_esperado=SHA) == ORIGINAL
    assert tamanho_artefato(caminho) == len(ORIGINAL)

    # Só o original.
    gz.unlink()
    assert caminho_guardado(caminho) == caminho
    assert abrir_artefato(caminho, sha256_esperado=SHA) == ORIGINAL
    assert tamanho_artefato(caminho) == len(ORIGINAL)


def test_abrir_artefato_recusa_sha_divergente_e_gzip_truncado(tmp_path: Path) -> None:
    caminho = tmp_path / "dados.json"
    gz = tmp_path / "dados.json.gz"

    caminho.write_bytes(ORIGINAL)
    with pytest.raises(CorpoDivergenteError):
        abrir_artefato(caminho, sha256_esperado="0" * 64)
    caminho.unlink()

    gz.write_bytes(gzip.compress(ORIGINAL))
    with pytest.raises(CorpoDivergenteError):
        abrir_artefato(caminho, sha256_esperado="0" * 64)

    gz.write_bytes(gzip.compress(ORIGINAL)[:-5])
    with pytest.raises(CorpoDivergenteError, match="gzip inválido"):
        abrir_artefato(caminho, sha256_esperado=SHA)
    with pytest.raises(CorpoDivergenteError, match="gzip inválido"):
        tamanho_artefato(caminho)


def test_tamanho_artefato_descompacta_em_fluxo_acima_de_um_bloco(tmp_path: Path) -> None:
    caminho = tmp_path / "grande.json"
    conteudo = b"[" + b"0123456789" * 200_000 + b"]"
    caminho.with_name("grande.json.gz").write_bytes(gzip.compress(conteudo))
    assert tamanho_artefato(caminho) == len(conteudo)
