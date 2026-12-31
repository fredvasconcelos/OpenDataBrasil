from pathlib import Path

from typer.testing import CliRunner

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
