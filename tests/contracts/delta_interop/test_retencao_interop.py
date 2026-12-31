"""Contrato de retenção com Delta real, OPTIMIZE e leitura da versão publicada."""

import hashlib
import json
from pathlib import Path
from unittest.mock import patch

import duckdb
import polars as pl
import pytest
from deltalake import DeltaTable, write_deltalake

from odb_catalog.retencao_aplicar import aplicar
from odb_catalog.retencao_gold import Catalogos, Referencia, relatorio
from tests.contracts.delta_interop.conftest import make_frame

pytestmark = pytest.mark.interop


def _estado(raiz: Path) -> dict[Path, tuple[int, bytes | None]]:
    return {
        p: (p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else None)
        for p in (raiz, *raiz.rglob("*"))
    }


def test_preserva_v1_apos_compactacao_na_v3(
    tmp_path: Path, duck: duckdb.DuckDBPyConnection
) -> None:
    raiz = tmp_path / "gold"
    tabela = raiz / "combinado" / "remessa" / "fato"
    for i in range(3):
        write_deltalake(tabela, make_frame([i]).to_arrow(), mode="append", partition_by=["uf"])
    delta = DeltaTable(tabela)
    delta.optimize.compact()
    assert delta.version() == 3
    delta.create_checkpoint()
    v1 = set(DeltaTable(tabela, version=1).file_uris())
    v3 = set(delta.file_uris())
    assert v1.isdisjoint(v3)
    (tabela / "_consolidacao.json").write_text("{}", encoding="utf-8")
    uri = "file:///lakehouse/gold/combinado/remessa/fato"
    dados = Catalogos(
        papeis={"vigente": ["desenvolvimento", "vitrine"]},
        referencias=[
            Referencia(1, "antigo", "fato", uri, 3),
            Referencia(2, "vigente", "fato", uri, 1),
        ],
    )
    saida = tmp_path / "saida"
    antes = _estado(raiz)
    with patch("odb_catalog.retencao_gold._ler_catalogos", return_value=dados):
        relatorio(
            catalogos=["vivo", "anterior"],
            raiz_gold=raiz,
            prefixos=[f"file:///lakehouse/gold={raiz}"],
            saida=saida,
            conferir_sha=True,
        )
    assert _estado(raiz) == antes
    assert not (saida / "bloqueios.jsonl").read_bytes()
    linhas = [json.loads(linha) for linha in (saida / "elegiveis.jsonl").read_text().splitlines()]
    caminhos = {linha["caminho"] for linha in linhas}
    assert caminhos == {str(p) for p in tabela.glob("uf=*/*.parquet")} - v1
    assert v3 <= caminhos
    for linha in linhas:
        assert linha["classe"] == "sobra_de_versao"
        assert linha["releases"] == ["antigo", "vigente"]
        arquivo = Path(linha["caminho"])
        assert linha["sha256"] == hashlib.sha256(arquivo.read_bytes()).hexdigest()
        assert linha["mtime_ns"] == arquivo.stat().st_mtime_ns
    resumo = json.loads((saida / "resumo.json").read_text())
    total = sum(Path(p).stat().st_size for p in caminhos)
    assert resumo["bytes_por_pasta"] == {"combinado": total, "combinado/remessa": total}
    assert resumo["bytes_por_classe"] == {"sobra_de_versao": total, "tabela_aposentada": 0}
    protegidos = json.loads((saida / "protegidos.json").read_text())
    assert len(protegidos) == 1
    assert protegidos[0]["papeis"] == ["desenvolvimento", "vitrine"]
    assert protegidos[0]["tabelas"][0]["delta_version"] == 1
    assert protegidos[0]["tabelas"][0]["catalogo"] == 2
    assert pl.scan_delta(tabela, version=1).collect().height == 2
    assert duck.execute(
        "SELECT obs_id FROM delta_scan(?, version => 1) ORDER BY obs_id", [str(tabela)]
    ).fetchall() == [(0,), (1,)]


def test_une_versoes_de_montagens_distintas_com_particao_escapada(tmp_path: Path) -> None:
    raiz = tmp_path / "gold com espaço"
    tabela = raiz / "fato"
    for i in range(3):
        write_deltalake(
            tabela, make_frame([i], uf="A B/C").to_arrow(), mode="overwrite", partition_by=["uf"]
        )
    dados = Catalogos(
        papeis={"a": ["retorno"], "b": ["protegido"]},
        referencias=[
            Referencia(1, "a", "fato", "file:///c8/gold/fato", 0),
            Referencia(2, "b", "fato", "file:///c6/gold/fato", 2),
        ],
    )
    saida = tmp_path / "saida"
    with patch("odb_catalog.retencao_gold._ler_catalogos", return_value=dados):
        relatorio(
            catalogos=["vivo", "anterior"],
            raiz_gold=raiz,
            prefixos=[f"/c8/gold={raiz}", f"/c6/gold={raiz}"],
            saida=saida,
        )
    assert not (saida / "bloqueios.jsonl").read_bytes()
    unico = json.loads((saida / "elegiveis.jsonl").read_text())
    sobra = Path(unico["caminho"])
    assert sobra.name == Path(DeltaTable(tabela, version=1).file_uris()[0]).name
    assert pl.read_parquet(sobra)["obs_id"].to_list() == [1]


def test_aplicacao_preserva_v1_no_delta_rs_e_duckdb(
    tmp_path: Path, duck: duckdb.DuckDBPyConnection
) -> None:
    raiz = tmp_path / "gold"
    fato, antiga = raiz / "fato", raiz / "antiga"
    for i in range(3):
        write_deltalake(fato, make_frame([i]).to_arrow(), mode="append", partition_by=["uf"])
    delta = DeltaTable(fato)
    delta.optimize.compact()
    assert delta.version() == 3
    delta.create_checkpoint()
    write_deltalake(antiga, make_frame([10]).to_arrow())
    vivos = set(DeltaTable(fato, version=1).file_uris())
    dados = Catalogos(
        papeis={"vigente": ["vitrine"]},
        referencias=[
            Referencia(1, "vigente", "fato", "/base/fato", 1),
            Referencia(1, "antigo", "fato", "/base/fato", 3),
            Referencia(1, "antigo", "antiga", "/base/antiga", 0),
        ],
    )
    saida = tmp_path / "relatorio"
    antes = _estado(fato / "_delta_log")
    prefixos = [f"/base={raiz}"]
    with (
        patch("odb_catalog.retencao_gold._ler_catalogos", return_value=dados),
        patch("odb_catalog.retencao_aplicar._servico") as abrir,
    ):
        servico = abrir.return_value.__enter__.return_value
        servico.armazenamento.return_value = None
        resumo = relatorio(catalogos=["vivo"], raiz_gold=raiz, prefixos=prefixos, saida=saida)
        resultado = aplicar(
            lista=saida / "elegiveis.jsonl",
            relatorio=saida,
            registro=tmp_path / "diario",
            aprovado_por="mantenedor",
            catalogos=["vivo"],
            raiz_gold=raiz,
            prefixos=prefixos,
            executar=True,
            max_lotes=2,
        )
    assert resultado["bytes_apagados"] == resumo["bytes_elegiveis"]
    assert resultado["releases_marcados"] == ["antigo"]
    assert not antiga.exists()
    assert _estado(fato / "_delta_log") == antes
    assert {str(p) for p in fato.glob("uf=*/*.parquet")} == vivos
    assert sorted(DeltaTable(fato, version=1).to_pyarrow_table()["obs_id"].to_pylist()) == [0, 1]
    assert duck.execute(
        "SELECT obs_id FROM delta_scan(?, version => 1) ORDER BY obs_id", [str(fato)]
    ).fetchall() == [(0,), (1,)]
