"""Interface do relatório da Gold."""

import json
from pathlib import Path
from unittest.mock import patch

import pytest
from typer.testing import CliRunner

from odb_catalog.retencao_gold import Catalogos
from odb_cli.main import app


def _argumentos(raiz: Path, saida: Path) -> list[str]:
    return [
        "gold",
        "retencao",
        "relatorio",
        "--catalogo",
        "vivo",
        "--raiz-gold",
        str(raiz),
        "--saida",
        str(saida),
    ]


def test_relatorio_aceita_montagens_e_catalogos_repetidos(tmp_path: Path) -> None:
    raiz, saida = tmp_path / "gold", tmp_path / "saida"
    raiz.mkdir()
    prefixos = [f"file:///lakehouse/gold={raiz}", f"file:///c8/gold={tmp_path / 'c8'}"]
    args = [*_argumentos(raiz, saida), "--catalogo", "anterior", "--conferir-sha"]
    for prefixo in prefixos:
        args.extend(["--prefixo", prefixo])
    with patch("odb_catalog.retencao_gold._ler_catalogos", return_value=Catalogos()) as ler:
        resultado = CliRunner().invoke(app, args)
    assert resultado.exit_code == 0, resultado.output
    ler.assert_called_once_with(["vivo", "anterior"])
    resumo = json.loads(resultado.stdout)
    assert resumo["prefixos"] == prefixos
    assert resumo["conferir_sha"]
    assert len(resumo["codigo_sha256"]) == 64
    assert {p.name for p in saida.iterdir()} == {
        "elegiveis.jsonl",
        "protegidos.json",
        "bloqueios.jsonl",
        "sem_referencia.jsonl",
        "resumo.json",
    }


def test_recusa_saida_existente_ou_dentro_da_gold_por_link(tmp_path: Path) -> None:
    raiz, link = tmp_path / "gold", tmp_path / "link"
    raiz.mkdir()
    link.symlink_to(raiz, target_is_directory=True)
    for saida in (tmp_path, link / "saida", raiz / "nova/saida"):
        resultado = CliRunner().invoke(app, _argumentos(raiz, saida))
        assert resultado.exit_code == 1
        assert "--saida" in resultado.output
    assert not list(raiz.iterdir())


@pytest.mark.parametrize("prefixo", ["sem_igual", "relativo=/g", "file:///base="])
def test_recusa_prefixo_invalido(tmp_path: Path, prefixo: str) -> None:
    raiz, saida = tmp_path / "gold", tmp_path / "saida"
    raiz.mkdir()
    args = [*_argumentos(raiz, saida), "--prefixo", prefixo]
    resultado = CliRunner().invoke(app, args)
    assert resultado.exit_code == 1
    assert "--prefixo" in resultado.output
    assert not saida.exists()


def test_erro_na_url_nao_expoe_credencial(tmp_path: Path) -> None:
    raiz, saida = tmp_path / "gold", tmp_path / "saida"
    raiz.mkdir()
    args = _argumentos(raiz, saida)
    args[args.index("vivo")] = "postgresql://teste:segredo@localhost:invalida/odb_test"
    resultado = CliRunner().invoke(app, args)
    assert resultado.exit_code == 1
    assert "URL de catálogo inválida" in resultado.output
    assert "segredo" not in resultado.output
    assert not saida.exists()
