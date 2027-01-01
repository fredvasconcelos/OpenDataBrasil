"""Interface do relatório da Gold."""

import json
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import pytest
from typer.testing import CliRunner

from odb_catalog.retencao_gold import Catalogos, Referencia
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


@pytest.mark.parametrize("comando", ["relatorio", "aplicar"])
def test_ajuda_inclui_servido(comando: str) -> None:
    resultado = CliRunner().invoke(app, ["gold", "retencao", comando, "--help"])
    assert resultado.exit_code == 0
    assert "--servido" in resultado.output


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
    ler.assert_called_once_with(["vivo", "anterior"], [])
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


def test_aplicar_exige_aprovador_e_ensaia_por_padrao(tmp_path: Path) -> None:
    raiz, saida = tmp_path / "gold", tmp_path / "relatorio"
    registro = tmp_path / "diario"
    (raiz / "fato/_delta_log").mkdir(parents=True)
    arquivo = raiz / "fato/part.parquet"
    arquivo.write_bytes(b"teste")
    dados = Catalogos(referencias=[Referencia(1, "antigo", "fato", "/base/fato", 0)])
    args = [*_argumentos(raiz, saida), "--prefixo", f"/base={raiz}"]
    servidos = sorted([str(uuid4()), str(uuid4())])
    for rid in reversed(servidos):
        args.extend(["--servido", rid])
    runner = CliRunner()
    with patch("odb_catalog.retencao_gold._ler_catalogos", return_value=dados) as ler:
        assert runner.invoke(app, args).exit_code == 0
        ler.assert_called_once_with(["vivo"], servidos[::-1])
        args[2] = "aplicar"
        args[args.index("--saida")] = "--relatorio"
        args.extend(["--lista", str(saida / "elegiveis.jsonl"), "--registro", str(registro)])
        assert runner.invoke(app, args).exit_code == 2
        assert runner.invoke(app, [*args, "--aprovado-por", " "]).exit_code == 1
        args.extend(["--aprovado-por", "mantenedor"])
        assert runner.invoke(app, [*args, "--max-lotes", "0"]).exit_code == 2
        indice = args.index("--servido")
        incompleto = runner.invoke(app, args[:indice] + args[indice + 2 :])
        assert incompleto.exit_code == 1
        assert "servidos diferentes" in incompleto.output
        ler.reset_mock()
        ensaio = runner.invoke(app, args)
        assert ensaio.exit_code == 0, ensaio.output
        ler.assert_called_once_with(["vivo"], servidos)
        assert json.loads(ensaio.stdout)["ensaio"]
        assert arquivo.read_bytes() == b"teste"
        with patch("odb_catalog.retencao_aplicar._servico") as abrir:
            abrir.return_value.__enter__.return_value.armazenamento.return_value = None
            resultado = runner.invoke(app, [*args, "--executar"])
        assert resultado.exit_code == 0, resultado.output
        assert json.loads(resultado.stdout)["bytes_apagados"] == 5
        assert not arquivo.exists()
