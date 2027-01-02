import gzip
import json
from dataclasses import asdict
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import Any

import pytest

from odb_ingestion import bronze_inventario
from odb_ingestion.bronze_inventario import InventarioInvalidoError, inventariar
from odb_ingestion.bronze_promocao import promover_lote
from odb_ingestion.sidra_batch import SidraPartition


def _gravar(caminho: Path, corpo: bytes) -> Path:
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho.write_bytes(corpo)
    return caminho


def _capturar(pasta: Path, periodo: str, corpo: bytes, *, comprimido: bool = False) -> Path:
    particao = SidraPartition("123", periodo, (("1", 1),), (("5", "Unidade"),), (), "0" * 64)
    dados = {
        "partition_sha256": particao.key,
        "partition": asdict(particao),
        "url": particao.url,
        "sha256": sha256(corpo).hexdigest(),
        "bytes": len(corpo),
        "retrieved_at": "2026-12-30T00:00:00+00:00",
        "http_status": 200,
        "headers": {"content-type": "application/json"},
        "rows": 1,
        "territories": {"1": ["1"]},
    }
    pasta = pasta / periodo
    corpo_armazenado = gzip.compress(corpo) if comprimido else corpo
    nome = "values.json.gz" if comprimido else "values.json"
    if comprimido:
        dados.update(
            stored_as="gzip",
            stored_sha256=sha256(corpo_armazenado).hexdigest(),
            stored_bytes=len(corpo_armazenado),
        )
    _gravar(pasta / "capture.json", json.dumps(dados).encode())
    _gravar(pasta / "attempt-123.json", b"{}")
    return _gravar(pasta / nome, corpo_armazenado)


def _jsonl(caminho: Path) -> list[dict[str, Any]]:
    return [json.loads(linha) for linha in caminho.read_text().splitlines()]


def _estado(raiz: Path) -> dict[Path, tuple[int, bytes | None]]:
    return {
        p: (p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else None)
        for p in (raiz, *raiz.rglob("*"))
    }


def test_inventario_classifica_e_preserva_as_raizes(tmp_path: Path) -> None:
    capturas, outras = tmp_path / "capturas", tmp_path / "outras-capturas"
    bronze, backup, saida = (tmp_path / nome for nome in ("bronze", "backup", "relatorio"))
    lote, outro = capturas / "lote-a", outras / "lote-b"
    tabela, outra_tabela = (p / "captura" / "t123" for p in (lote, outro))
    corpo_a, corpo_b, corpo_c = b"[1]", b"[22]", b"[333]"
    primeiro = _capturar(tabela / "bronze", "2020", corpo_a)
    comprimido = _capturar(tabela / "bronze", "2021", corpo_b, comprimido=True)
    terceiro = _capturar(tabela / "bronze", "2022", corpo_c)
    repetido = _capturar(outra_tabela / "bronze", "2020", corpo_a)
    hardlink = repetido.with_name("corpo-auxiliar")
    hardlink.hardlink_to(repetido)
    copia = _capturar(backup / "ibge-sidra-integral" / "t123", "2021", corpo_b)
    derivado = _gravar(tabela / "lakehouse" / "gold" / "arquivo", b"delta")
    derivado.with_name("alias").hardlink_to(derivado)
    (outra_tabela / "lakehouse").mkdir()
    relativo = Path("fonte/dataset/quarantine/20261230t000000z-1234abcd/dados.dbc")
    curado = _gravar(bronze / relativo, b"conteudo dbc")
    lotes = _gravar(tmp_path / "lotes.json", json.dumps([str(lote)]).encode())
    raizes = (capturas, outras, bronze, backup)
    antes = {raiz: _estado(raiz) for raiz in raizes}

    inventariar(
        capturas=[capturas, outras],
        bronze=bronze,
        backup=backup,
        saida=saida,
        lotes_integrados=lotes,
        conferir_sha=True,
    )

    assert {raiz: _estado(raiz) for raiz in raizes} == antes
    artefatos = {Path(a["locator_primary"]): a for a in _jsonl(saida / "artefatos.jsonl")}
    assert artefatos.keys() == {primeiro, comprimido, terceiro, repetido, curado}
    recibo = comprimido.with_name("capture.json")
    dados = json.loads(recibo.read_text())
    assert artefatos[comprimido] == {
        "source_id": "ibge-sidra-integral",
        "dataset_id": "t123",
        "capture_key": dados["partition_sha256"],
        "sha256": sha256(corpo_b).hexdigest(),
        "size_bytes": len(corpo_b),
        "stored_as": "gzip",
        "stored_sha256": sha256(comprimido.read_bytes()).hexdigest(),
        "stored_bytes": comprimido.stat().st_size,
        "locator_primary": str(comprimido),
        "locator_backup": str(copia),
        "origem": {
            k: dados[k] for k in ("url", "partition", "retrieved_at", "http_status", "headers")
        },
        "lote": str(lote),
        "integrado": True,
        "sha_conferido": True,
        "recibos": [str(recibo), str(comprimido.with_name("attempt-123.json"))],
    }
    assert artefatos[repetido]["integrado"] is False
    assert artefatos[curado]["integrado"] is None
    assert artefatos[curado]["source_id"] == "fonte"
    assert artefatos[curado]["dataset_id"] == "dataset"
    assert artefatos[curado]["capture_key"] == Path(*relativo.parts[2:]).as_posix()
    assert artefatos[terceiro]["locator_backup"] is None
    assert _jsonl(saida / "repetidos.jsonl") == [
        {
            "sha256": sha256(corpo_a).hexdigest(),
            "caminhos": sorted([str(primeiro), str(repetido)]),
            "contagem": 2,
            "bytes": 2 * len(corpo_a),
        }
    ]
    assert _jsonl(saida / "derivados.jsonl") == [
        {
            "caminho": str(tabela / "lakehouse"),
            "lote": str(lote),
            "integrado": True,
            "candidato_b1": True,
            "contagem": 1,
            "bytes": len(b"delta"),
        },
        {
            "caminho": str(outra_tabela / "lakehouse"),
            "lote": str(outro),
            "integrado": False,
            "candidato_b1": False,
            "contagem": 0,
            "bytes": 0,
        },
    ]
    resumo = json.loads((saida / "resumo.json").read_text())
    assert resumo["classes"] == {
        "original_com_backup": {"contagem": 1, "bytes": comprimido.stat().st_size},
        "original_sem_segunda_copia": {
            "contagem": 4,
            "bytes": len(corpo_a) * 2 + len(corpo_c) + curado.stat().st_size,
        },
        "derivado": {"contagem": 1, "bytes": len(b"delta")},
        "repetido": {"contagem": 2, "bytes": len(corpo_a) * 2},
    }
    assert resumo["raizes"].keys() == {str(p) for p in raizes}
    assert resumo["raizes"][str(outras)]["contagem"] == 3
    assert resumo["raizes"][str(capturas)]["contagem"] == 10
    assert resumo["total"]["contagem"] == 17
    assert resumo["duracao_segundos"] >= 0
    assert (
        resumo["codigo_sha256"] == sha256(Path(bronze_inventario.__file__).read_bytes()).hexdigest()
    )


@pytest.mark.parametrize(
    ("tabela", "lote"),
    [
        ("carga/t123", "carga"),
        ("carga/staging56/t123", "carga/staging56"),
        ("pia/captura2/t123-vars-0dc386fd", "pia/captura2"),
        ("remessa/sub/pasta/t123", "remessa/sub/pasta"),
        ("remessa/sub/captura/t123", "remessa/sub"),
        ("carga/t123-history", "carga"),
        ("retomada/rec/preflight-t123-inicial", "retomada/rec"),
    ],
)
def test_inventario_identifica_lote_pela_pasta_da_tabela(
    tmp_path: Path, tabela: str, lote: str
) -> None:
    raiz, bronze, saida = (tmp_path / nome for nome in ("logs", "bronze", "saida"))
    bronze.mkdir()
    corpo = _capturar(raiz / tabela / "bronze", "2020", b"[1]")
    _gravar(raiz / tabela / "lakehouse" / "gold", b"delta")
    lotes = _gravar(tmp_path / "lotes.json", json.dumps([str(raiz / lote)]).encode())
    inicio = datetime.now(UTC)
    inventariar(capturas=[raiz], bronze=bronze, saida=saida, lotes_integrados=lotes)

    (artefato,) = _jsonl(saida / "artefatos.jsonl")
    assert artefato["locator_primary"] == str(corpo)
    assert artefato["dataset_id"] == "t123"
    assert artefato["lote"] == str(raiz / lote)
    assert artefato["integrado"] is True
    derivados = _jsonl(saida / "derivados.jsonl")
    assert bool(derivados) == (Path(tabela).parent.name == "captura")
    resumo = json.loads((saida / "resumo.json").read_text())
    instante = datetime.fromisoformat(resumo["gerado_em"])
    assert instante.tzinfo == UTC
    assert inicio <= instante <= datetime.now(UTC)


def test_inventario_recusa_pasta_de_tabela_diferente_do_recibo(tmp_path: Path) -> None:
    raiz, bronze = tmp_path / "logs", tmp_path / "bronze"
    bronze.mkdir()
    _capturar(raiz / "carga" / "t124-history" / "bronze", "2020", b"[1]")
    with pytest.raises(InventarioInvalidoError, match="Metadados de captura"):
        inventariar(capturas=[raiz], bronze=bronze, saida=tmp_path / "saida")


def test_sha_registrado_sem_conferencia_e_divergencia_com_conferencia(tmp_path: Path) -> None:
    lote = tmp_path / "lote"
    corpo = _capturar(lote / "captura" / "t123" / "bronze", "2020", b"[1]")
    corpo.write_bytes(b"[2]")
    bronze = tmp_path / "bronze"
    bronze.mkdir()
    saida = tmp_path / "relatorio"
    inventariar(capturas=[lote], bronze=bronze, saida=saida)

    (artefato,) = _jsonl(saida / "artefatos.jsonl")
    assert artefato["sha256"] == sha256(b"[1]").hexdigest()
    assert artefato["sha_conferido"] is False
    assert artefato["integrado"] is None
    outra_saida = tmp_path / "outro-relatorio"
    with pytest.raises(InventarioInvalidoError, match="SHA-256 armazenado diverge"):
        inventariar(capturas=[lote], bronze=bronze, saida=outra_saida, conferir_sha=True)
    assert not outra_saida.exists()


def test_conferencia_do_gzip_usa_o_sha_do_corpo_descompactado(tmp_path: Path) -> None:
    lote = tmp_path / "lote"
    corpo = _capturar(lote / "captura" / "t123" / "bronze", "2020", b"[1]", comprimido=True)
    caminho = corpo.with_name("capture.json")
    dados = json.loads(caminho.read_text())
    dados["sha256"] = sha256(b"[2]").hexdigest()
    caminho.write_text(json.dumps(dados))
    bronze = tmp_path / "bronze"
    bronze.mkdir()

    with pytest.raises(InventarioInvalidoError, match="descompactado diverge"):
        inventariar(capturas=[lote], bronze=bronze, saida=tmp_path / "saida", conferir_sha=True)


def test_hardlink_em_backup_nao_conta_como_segunda_copia(tmp_path: Path) -> None:
    bronze = tmp_path / "bronze"
    backup = tmp_path / "backup"
    relativo = Path("fonte/dataset/20261230t000000z-1234abcd/dados.dbc")
    corpo = _gravar(bronze / relativo, b"conteudo")
    alias = corpo.with_name("alias.dbc")
    alias.hardlink_to(corpo)
    copia = backup / relativo
    copia.parent.mkdir(parents=True)
    copia.hardlink_to(corpo)
    saida = tmp_path / "saida"

    inventariar(capturas=[], bronze=bronze, backup=backup, saida=saida)

    artefatos = _jsonl(saida / "artefatos.jsonl")
    assert {a["locator_primary"] for a in artefatos} == {str(corpo), str(alias)}
    assert all(a["locator_backup"] is None for a in artefatos)
    (grupo,) = _jsonl(saida / "repetidos.jsonl")
    assert grupo["caminhos"] == sorted([str(corpo), str(alias)])
    assert grupo["contagem"] == 1
    assert grupo["bytes"] == len(b"conteudo")
    resumo = json.loads((saida / "resumo.json").read_text())
    assert resumo["total"] == {"contagem": 1, "bytes": len(b"conteudo")}


def test_inventario_conta_so_o_gzip_e_inclui_os_recibos_das_copias(tmp_path: Path) -> None:
    logs, bronze, saida = (tmp_path / nome for nome in ("logs", "bronze", "saida"))
    for nome in ("a", "b"):
        lote = logs / nome
        corpo = _capturar(lote / "captura/t123/bronze", "2020", b"[1]")
        chave = json.loads(corpo.with_name("capture.json").read_text())["partition_sha256"]
        corpo.parent.rename(corpo.parent.with_name(chave))
        assert not promover_lote(lote, destino_raiz=bronze, executar=True).erros
    inventariar(capturas=[logs], bronze=bronze, saida=saida, conferir_sha=True)
    classes = json.loads((saida / "resumo.json").read_text())["classes"]
    assert classes["promovida"] == {"contagem": 2, "bytes": 0}
    assert classes["repetido"] == {"contagem": 0, "bytes": 0}
    (artefato,) = _jsonl(saida / "artefatos.jsonl")
    assert artefato["lote"] is None
    assert artefato["stored_as"] == "gzip"
    assert artefato["sha_conferido"] is True
    assert artefato["sha256"] == sha256(b"[1]").hexdigest()
    destino = bronze / "ibge-sidra-integral" / "t123" / artefato["capture_key"]
    assert set(artefato["recibos"]) == {
        str(pasta / nome)
        for pasta in (destino, destino / "recibos/b")
        for nome in ("capture.json", "attempt-123.json")
    }
    assert classes["original_sem_segunda_copia"] == {
        "contagem": 1,
        "bytes": (destino / "values.json.gz").stat().st_size,
    }


def test_inventario_aceita_gzip_anterior_ao_campo_stored_as(tmp_path: Path) -> None:
    logs, bronze, saida = (tmp_path / nome for nome in ("logs", "bronze", "saida"))
    bronze.mkdir()
    corpo = _capturar(logs / "lote/t123/bronze", "2020", b"[1]", comprimido=True)
    recibo = corpo.with_name("capture.json")
    dados = json.loads(recibo.read_text())
    recibo.write_text(json.dumps({k: v for k, v in dados.items() if not k.startswith("stored_")}))
    inventariar(capturas=[logs], bronze=bronze, saida=saida, conferir_sha=True)
    (artefato,) = _jsonl(saida / "artefatos.jsonl")
    assert artefato["sha_conferido"] is True
    assert artefato["stored_sha256"] == sha256(corpo.read_bytes()).hexdigest()


def test_inventario_volume_gz_sem_original_e_com_os_dois(tmp_path: Path) -> None:
    bronze, saida = tmp_path / "bronze", tmp_path / "saida"
    conteudo_a = b'[{"V": "1"}]'
    conteudo_b = b'[{"V": "2"}]'
    gz_bytes_a = gzip.compress(conteudo_a, compresslevel=6, mtime=0)
    snap_a = Path("ibge-sidra/ibge-sidra-1/20261230t000000z-1234abcd")
    snap_b = Path("ibge-sidra/ibge-sidra-2/20261230t000000z-1234abcd")
    so_gz = _gravar(bronze / snap_a / "dados.json.gz", gz_bytes_a)
    original_b = _gravar(bronze / snap_b / "dados.json", conteudo_b)
    _gravar(bronze / snap_b / "dados.json.gz", gzip.compress(b"ignorado"))

    inventariar(capturas=[], bronze=bronze, saida=saida, conferir_sha=True)

    artefatos = {a["dataset_id"]: a for a in _jsonl(saida / "artefatos.jsonl")}
    assert artefatos.keys() == {"ibge-sidra-1", "ibge-sidra-2"}
    assert artefatos["ibge-sidra-1"] == {
        "source_id": "ibge-sidra",
        "dataset_id": "ibge-sidra-1",
        "capture_key": "20261230t000000z-1234abcd/dados.json",
        "sha256": sha256(conteudo_a).hexdigest(),
        "size_bytes": len(conteudo_a),
        "stored_as": "gzip",
        "stored_sha256": sha256(gz_bytes_a).hexdigest(),
        "stored_bytes": len(gz_bytes_a),
        "locator_primary": str(so_gz),
        "locator_backup": None,
        "origem": {},
        "lote": None,
        "integrado": None,
        "sha_conferido": True,
        "recibos": [],
    }
    assert artefatos["ibge-sidra-2"]["stored_as"] == "original"
    assert artefatos["ibge-sidra-2"]["locator_primary"] == str(original_b)
    assert artefatos["ibge-sidra-2"]["sha256"] == sha256(conteudo_b).hexdigest()


def test_inventario_volume_gz_truncado_falha(tmp_path: Path) -> None:
    bronze = tmp_path / "bronze"
    snap = Path("ibge-sidra/ibge-sidra-1/20261230t000000z-1234abcd")
    _gravar(bronze / snap / "dados.json.gz", gzip.compress(b"[1, 2, 3]")[:-5])
    with pytest.raises(InventarioInvalidoError, match="Gzip inválido"):
        inventariar(capturas=[], bronze=bronze, saida=tmp_path / "saida")


def test_inventario_volume_gz_original_da_fonte_segue_como_artefato(tmp_path: Path) -> None:
    bronze = tmp_path / "bronze"
    snap = Path("cgu-arquivos/cgu-1/20261230t000000z-1234abcd")
    fisico = gzip.compress(b"a;b\n1;2\n", mtime=0)
    _gravar(bronze / snap / "dados.csv.gz", fisico)
    inventariar(capturas=[], bronze=bronze, saida=tmp_path / "saida", conferir_sha=True)
    (artefato,) = _jsonl(tmp_path / "saida" / "artefatos.jsonl")
    assert artefato["capture_key"] == "20261230t000000z-1234abcd/dados.csv.gz"
    assert artefato["stored_as"] == "original"
    assert artefato["sha256"] == sha256(fisico).hexdigest()
