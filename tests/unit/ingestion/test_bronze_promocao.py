"""Preservação dos originais e retomada da promoção SIDRA."""

import fcntl
import gzip
import json
from datetime import UTC
from hashlib import sha256
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from odb_ingestion.bronze_promocao import PromocaoParticao, promover_lote
from odb_ingestion.corpo import INDICE, CorpoDivergenteError, abrir_corpo

CORPO = '[  {"V":"1.00", "local":"São Paulo"} ]\r\n'.encode()
SHA = sha256(CORPO).hexdigest()
CHAVE = "a" * 64


def _capturar(lote: Path, tabela: str = "captura/t123", corpo: bytes = CORPO) -> Path:
    pasta = lote / tabela / "bronze" / CHAVE
    pasta.mkdir(parents=True)
    recibo = {
        "partition_sha256": CHAVE,
        "partition": {"table": "123"},
        "sha256": sha256(corpo).hexdigest(),
        "bytes": len(corpo),
        "url": f"https://exemplo.invalid/{lote.name}/{tabela}",
    }
    (pasta / "capture.json").write_text(json.dumps(recibo))
    (pasta / "values.json").write_bytes(corpo)
    (pasta / "attempt-123.json").write_text(json.dumps({"url": recibo["url"]}))
    (pasta / "contrato.json").write_text("{}")
    (pasta / "execution.json").write_text("{}")
    return pasta


def _estado(raiz: Path) -> dict[Path, tuple[int, bytes | None]]:
    return {
        p: (p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else None) for p in raiz.rglob("*")
    }


def _destino(raiz: Path) -> Path:
    return raiz / "ibge-sidra-integral" / "t123" / CHAVE


def test_ensaio_calcula_compressao_e_repeticoes_sem_gravar(tmp_path: Path) -> None:
    lote = tmp_path / "lote"
    _capturar(lote)
    _capturar(lote, "captura2/t123-history")
    registrar = Mock()
    antes = _estado(tmp_path)
    simuladas: dict[Path, str] = {}
    resultado = promover_lote(
        lote,
        destino_raiz=tmp_path / "bronze",
        diario=tmp_path / "diario.jsonl",
        ao_promover=registrar,
        simuladas=simuladas,
    )
    assert resultado.particoes == resultado.promovidas == resultado.de_outro_lote == 1
    assert resultado.bytes_originais == len(CORPO)
    assert resultado.bytes_gzip == len(gzip.compress(CORPO, compresslevel=6, mtime=0))
    assert not resultado.erros
    sub = promover_lote(lote / "captura2", destino_raiz=tmp_path / "bronze", simuladas=simuladas)
    assert sub.particoes == sub.repetidas == 1
    assert sub.bytes_gzip == 0
    registrar.assert_not_called()
    assert _estado(tmp_path) == antes


@pytest.mark.parametrize("tabela", ["captura/t123", "t123-vars-b5b3fd55", "t123-history"])
def test_promove_confere_e_rele_pela_origem(tmp_path: Path, tabela: str) -> None:
    lote, raiz, diario = (tmp_path / p for p in ("lote", "bronze", "diario.jsonl"))
    origem = _capturar(lote, tabela)
    antes = _estado(origem)
    original = origem / "values.json"
    destino = _destino(raiz)
    gzip_esperado = gzip.compress(CORPO, compresslevel=6, mtime=0)
    chamadas = []

    def conferir(promocao: PromocaoParticao) -> None:
        assert original.read_bytes() == CORPO
        assert promocao.origem == origem
        assert promocao.destino == destino
        assert promocao.sha256 == SHA
        assert promocao.stored_sha256 == sha256(gzip_esperado).hexdigest()
        assert promocao.stored_bytes == len(gzip_esperado)
        assert promocao.verificado_em.tzinfo == UTC
        assert (destino / "values.json.gz").read_bytes() == gzip_esperado
        assert abrir_corpo(destino) == CORPO
        assert json.loads((lote / INDICE).read_bytes()) == {
            "versao": 1,
            "particoes": {origem.relative_to(lote).as_posix(): promocao.localizador()},
        }
        chamadas.append(promocao)

    resultado = promover_lote(
        lote, destino_raiz=raiz, executar=True, ao_promover=conferir, diario=diario
    )
    assert not resultado.erros
    assert resultado.particoes == resultado.promovidas == len(chamadas) == 1
    assert resultado.bytes_gzip == len(gzip_esperado)
    assert json.loads(diario.read_text())["estado"] == "promovida"
    del antes[original]
    assert _estado(origem) == antes
    assert abrir_corpo(origem) == CORPO
    assert (destino / "attempt-123.json").read_bytes() == (origem / "attempt-123.json").read_bytes()
    dados = json.loads((destino / "capture.json").read_bytes())
    assert dados == {
        **json.loads((origem / "capture.json").read_bytes()),
        "stored_as": "gzip",
        "stored_bytes": len(gzip_esperado),
        "stored_sha256": sha256(gzip_esperado).hexdigest(),
    }
    depois = _estado(tmp_path)
    retomada = promover_lote(lote, destino_raiz=raiz, executar=True, ao_promover=conferir)
    assert retomada.ja_promovidas == 1
    assert len(chamadas) == 1
    assert _estado(tmp_path) == depois


def test_repetidas_em_outro_lote_e_subpasta_preservam_recibos(tmp_path: Path) -> None:
    a, b = tmp_path / "logs/a", tmp_path / "logs/sub/b"
    raiz = tmp_path / "bronze"
    _capturar(a)
    segunda = _capturar(b)
    terceira = _capturar(b, "captura2/t123-history")
    assert promover_lote(a, destino_raiz=raiz, executar=True).promovidas == 1
    destino = _destino(raiz)
    antes = _estado(destino)
    resultado = promover_lote(b, destino_raiz=raiz, executar=True)
    assert resultado.repetidas == resultado.de_outro_lote == 1
    assert resultado.bytes_gzip == 0
    assert promover_lote(b / "captura2", destino_raiz=raiz, executar=True).repetidas == 1
    assert _estado(destino).items() >= antes.items()
    for pasta, slug in [(segunda, "sub__b"), (terceira, "sub__b__captura2")]:
        for nome in ("attempt-123.json", "capture.json"):
            copia = destino / "recibos" / slug / nome
            assert copia.read_bytes() == (pasta / nome).read_bytes()
        assert abrir_corpo(pasta) == CORPO
        assert not (pasta / "values.json").exists()


@pytest.mark.parametrize("campo", ["sha256", "bytes"])
def test_origem_divergente_nao_publica(tmp_path: Path, campo: str) -> None:
    lote, raiz = tmp_path / "lote", tmp_path / "bronze"
    pasta = _capturar(lote)
    recibo = pasta / "capture.json"
    dados = json.loads(recibo.read_text())
    dados[campo] = "0" * 64 if campo == "sha256" else 0
    recibo.write_text(json.dumps(dados))
    antes = _estado(pasta)
    resultado = promover_lote(lote, destino_raiz=raiz, executar=True)
    assert len(resultado.erros) == 1
    assert not raiz.exists()
    assert not (lote / INDICE).exists()
    assert _estado(pasta) == antes


def test_destino_com_outro_sha_nao_recebe_nem_recibos(tmp_path: Path) -> None:
    a, b, raiz = (tmp_path / p for p in ("a", "b", "bronze"))
    _capturar(a)
    origem = _capturar(b, corpo=b"[]")
    promover_lote(a, destino_raiz=raiz, executar=True)
    antes = _estado(raiz)
    resultado = promover_lote(b, destino_raiz=raiz, executar=True)
    assert "SHA-256" in resultado.erros[0]["motivo"]
    assert _estado(raiz) == antes
    assert not (b / INDICE).exists()
    assert (origem / "values.json").read_bytes() == b"[]"


@pytest.mark.parametrize("falha_catalogo", [True, False])
def test_retomada_apos_indice_reconfere_e_registra(tmp_path: Path, falha_catalogo: bool) -> None:
    lote, raiz = tmp_path / "lote", tmp_path / "bronze"
    origem = _capturar(lote)
    original = origem / "values.json"
    registrar = Mock(side_effect=RuntimeError("falhou") if falha_catalogo else None)
    if falha_catalogo:
        resultado = promover_lote(lote, destino_raiz=raiz, executar=True, ao_promover=registrar)
    else:
        remover = Path.unlink

        def interromper(p: Path, *, missing_ok: bool = False) -> None:
            if p == original:
                raise OSError("falhou")
            remover(p, missing_ok=missing_ok)

        with patch.object(Path, "unlink", interromper):
            resultado = promover_lote(lote, destino_raiz=raiz, executar=True, ao_promover=registrar)
    assert resultado.erros[0]["motivo"] == "falhou"
    assert original.read_bytes() == CORPO
    indice = (lote / INDICE).read_bytes()
    antes = _estado(raiz)
    registrar.side_effect = None
    retomada = promover_lote(lote, destino_raiz=raiz, executar=True, ao_promover=registrar)
    assert retomada.promovidas == 1
    assert registrar.call_count == 2
    assert _estado(raiz) == antes
    assert (lote / INDICE).read_bytes() == indice
    assert not original.exists()
    assert abrir_corpo(origem) == CORPO


def test_retomada_recusa_gzip_truncado(tmp_path: Path) -> None:
    lote, raiz = tmp_path / "lote", tmp_path / "bronze"
    origem = _capturar(lote)
    promover_lote(lote, destino_raiz=raiz, executar=True)
    corpo = _destino(raiz) / "values.json.gz"
    corpo.write_bytes(corpo.read_bytes()[:-2])
    with pytest.raises(CorpoDivergenteError):
        abrir_corpo(origem)
    resultado = promover_lote(lote, destino_raiz=raiz, executar=True)
    assert resultado.erros
    assert not resultado.ja_promovidas
    (origem / "values.json").write_bytes(CORPO)
    assert promover_lote(lote, destino_raiz=raiz, executar=True).erros
    assert (origem / "values.json").read_bytes() == CORPO


def test_trava_impede_duas_execucoes(tmp_path: Path) -> None:
    lote = tmp_path / "lote"
    origem = _capturar(lote)
    with (lote / ".promocao.lock").open("a") as trava:
        fcntl.flock(trava, fcntl.LOCK_EX)
        with pytest.raises(BlockingIOError, match="já em execução"):
            promover_lote(lote, destino_raiz=tmp_path / "bronze", executar=True)
    assert (origem / "values.json").read_bytes() == CORPO


def test_retomada_apos_queda_antes_do_manifesto_nao_reescreve_gzip(tmp_path: Path) -> None:
    lote, raiz = tmp_path / "lote", tmp_path / "bronze"
    origem = _capturar(lote)

    def interromper(temporario: Path, destino: Path) -> None:
        if destino.name == "capture.json":
            raise OSError("Interrupção antes do manifesto")
        temporario.rename(destino)

    with patch("odb_ingestion.bronze_promocao.os.replace", interromper):
        resultado = promover_lote(lote, destino_raiz=raiz, executar=True)
    assert resultado.erros
    assert (origem / "values.json").read_bytes() == CORPO
    assert not (lote / INDICE).exists()
    corpo = _destino(raiz) / "values.json.gz"
    assert list(corpo.parent.iterdir()) == [corpo]
    antes = corpo.stat()
    assert promover_lote(lote, destino_raiz=raiz, executar=True).promovidas == 1
    assert corpo.stat().st_ino == antes.st_ino
    assert corpo.stat().st_mtime_ns == antes.st_mtime_ns
    assert abrir_corpo(origem) == CORPO


def test_alteracao_durante_registro_preserva_novos_bytes(tmp_path: Path) -> None:
    lote, raiz = tmp_path / "lote", tmp_path / "bronze"
    origem = _capturar(lote)

    def alterar(promocao: PromocaoParticao) -> None:
        (promocao.origem / "values.json").write_bytes(b"[]")

    resultado = promover_lote(lote, destino_raiz=raiz, executar=True, ao_promover=alterar)
    assert "Origem alterada" in resultado.erros[0]["motivo"]
    assert (origem / "values.json").read_bytes() == b"[]"
    assert abrir_corpo(_destino(raiz)) == CORPO


def test_diario_nao_pode_alterar_recibo(tmp_path: Path) -> None:
    lote, raiz = tmp_path / "lote", tmp_path / "bronze"
    origem = _capturar(lote)
    antes = _estado(origem)
    diario = tmp_path / "diario.jsonl"
    diario.symlink_to(origem / "capture.json")
    with pytest.raises(ValueError, match="diário"):
        promover_lote(lote, destino_raiz=raiz, executar=True, diario=diario)
    assert _estado(origem) == antes
    assert not raiz.exists()


def test_falha_ao_sincronizar_indice_preserva_origem_e_permite_retomada(tmp_path: Path) -> None:
    lote, raiz = tmp_path / "lote", tmp_path / "bronze"
    origem = _capturar(lote)
    registrar = Mock()

    def sincronizar(pasta: Path) -> None:
        if pasta == lote:
            raise OSError("Falha ao sincronizar o índice")

    with patch("odb_ingestion.bronze_promocao._sincronizar", sincronizar):
        for _ in range(2):
            resultado = promover_lote(lote, destino_raiz=raiz, executar=True, ao_promover=registrar)
            assert "sincronizar" in resultado.erros[0]["motivo"]
            registrar.assert_not_called()
            assert (origem / "values.json").read_bytes() == CORPO
            assert (lote / INDICE).is_file()
    resultado = promover_lote(lote, destino_raiz=raiz, executar=True, ao_promover=registrar)
    assert resultado.promovidas == 1
    registrar.assert_called_once()
    assert abrir_corpo(origem) == CORPO


def test_destino_com_sha_fisico_valido_e_original_alterado_recusa_recibos(tmp_path: Path) -> None:
    a, b, raiz = (tmp_path / p for p in ("a", "b", "bronze"))
    _capturar(a)
    segunda = _capturar(b)
    promover_lote(a, destino_raiz=raiz, executar=True)
    destino = _destino(raiz)
    alterado = gzip.compress(CORPO.rstrip(), compresslevel=6, mtime=0)
    (destino / "values.json.gz").write_bytes(alterado)
    recibo = destino / "capture.json"
    dados = json.loads(recibo.read_text())
    dados.update(stored_bytes=len(alterado), stored_sha256=sha256(alterado).hexdigest())
    recibo.write_text(json.dumps(dados))
    antes = _estado(destino)
    resultado = promover_lote(b, destino_raiz=raiz, executar=True)
    assert "SHA-256" in resultado.erros[0]["motivo"]
    assert _estado(destino) == antes
    assert (segunda / "values.json").read_bytes() == CORPO


def test_lote_aninhado_fica_para_a_propria_promocao(tmp_path: Path) -> None:
    pai = tmp_path / "logs/recuperacao472"
    raiz = tmp_path / "bronze"
    _capturar(pai, "t123-history")
    filho = _capturar(pai / "lote-001", "captura/t124")
    resultado = promover_lote(pai, destino_raiz=raiz, executar=True)
    assert resultado.particoes == resultado.promovidas == resultado.de_outro_lote == 1
    assert (filho / "values.json").is_file()
    chaves = json.loads((pai / INDICE).read_text())["particoes"]
    assert not any(chave.startswith("lote-001/") for chave in chaves)
