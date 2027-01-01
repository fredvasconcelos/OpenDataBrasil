import json
from pathlib import Path
from unittest.mock import patch

import pytest
from typer.testing import CliRunner

from odb_cli import bronze
from odb_cli.main import app


def test_comando_bronze_inventario_aceita_raizes_repetidas(tmp_path: Path) -> None:
    primeira, segunda, bronze, saida = (
        tmp_path / nome for nome in ("primeira", "segunda", "bronze", "saida")
    )
    for raiz in (primeira, segunda, bronze):
        raiz.mkdir()

    resultado = CliRunner().invoke(
        app,
        [
            "bronze",
            "inventario",
            "--capturas",
            str(primeira),
            "--capturas",
            str(segunda),
            "--bronze",
            str(bronze),
            "--saida",
            str(saida),
        ],
    )

    assert resultado.exit_code == 0, resultado.output
    assert (saida / "resumo.json").is_file()


def test_comando_recusa_saida_dentro_da_raiz_mesmo_por_link(tmp_path: Path) -> None:
    capturas, bronze, backup, alias = (
        tmp_path / nome for nome in ("capturas", "bronze", "backup", "alias")
    )
    for raiz in (capturas, bronze, backup):
        raiz.mkdir()
    alias.symlink_to(backup, target_is_directory=True)
    for raiz in (capturas, bronze, backup, alias):
        saida = raiz / "saida"
        resultado = CliRunner().invoke(
            app,
            [
                "bronze",
                "inventario",
                "--capturas",
                str(capturas),
                "--bronze",
                str(bronze),
                "--backup",
                str(backup),
                "--saida",
                str(saida),
            ],
        )
        assert resultado.exit_code == 1, resultado.output
        assert "fora das raízes inspecionadas" in resultado.output
        assert not saida.exists()


def test_registrar_recusa_inventario_antigo_antes_de_conectar(tmp_path: Path) -> None:
    (tmp_path / "resumo.json").write_text("{}")
    resultado = CliRunner().invoke(
        app,
        [
            "bronze",
            "registrar",
            "--inventario",
            str(tmp_path),
            "--localizador",
            "/logs=data/logs",
            "--executar",
        ],
    )
    assert resultado.exit_code == 1, resultado.output
    assert "gerado_em" in resultado.output


@pytest.mark.parametrize("executar", [False, True])
def test_registrar_repassa_localizadores_e_so_confirma_com_executar(
    tmp_path: Path, *, executar: bool
) -> None:
    argumentos = ["bronze", "registrar", "--inventario", str(tmp_path)]
    regras = ["/logs=data/logs", "/backup=backups/bronze"]
    for regra in regras:
        argumentos.extend(["--localizador", regra])
    if executar:
        argumentos.append("--executar")

    resumo = {"executado": executar, "blobs_novos": 2}
    with (
        patch.object(bronze, "make_engine") as fabrica,
        patch.object(bronze, "registrar", return_value=resumo) as registrar,
    ):
        resultado = CliRunner().invoke(app, argumentos)
    assert resultado.exit_code == 0, resultado.output
    assert json.loads(resultado.output) == resumo
    registrar.assert_called_once_with(
        fabrica.return_value, inventario=tmp_path, localizadores=regras, executar=executar
    )
    fabrica.return_value.dispose.assert_called_once()
