import json
from hashlib import sha256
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


@pytest.mark.parametrize("executar", [False, True])
def test_promover_varios_lotes_e_total(tmp_path: Path, executar: bool) -> None:
    destino = tmp_path / "bronze"
    diario = tmp_path / "diario.jsonl"
    argumentos = ["bronze", "promover", "--destino", str(destino), "--diario", str(diario)]
    for nome in ("a", "b"):
        lote = tmp_path / nome
        pasta = lote / "t123/bronze" / ("a" * 64)
        pasta.mkdir(parents=True)
        (pasta / "values.json").write_bytes(b"[]")
        (pasta / "capture.json").write_text(
            json.dumps(
                {
                    "sha256": sha256(b"[]").hexdigest(),
                    "bytes": 2,
                    "partition_sha256": pasta.name,
                    "partition": {"table": "123"},
                }
            )
        )
        argumentos.extend(["--lote", str(lote)])
    if executar:
        argumentos.append("--executar")
    with (
        patch.object(bronze, "make_engine") as fabrica,
        patch.object(bronze, "registrar_promocao") as registrar,
    ):
        resultado = CliRunner().invoke(app, argumentos)
    assert resultado.exit_code == 0, resultado.output
    resumo = json.loads(resultado.output)
    assert resumo["executado"] is executar
    assert len(resumo["lotes"]) == 2
    assert resumo["total"]["particoes"] == 2
    assert resumo["total"]["promovidas"] == resumo["total"]["repetidas"] == 1
    assert resumo["total"]["erros"] == 0
    if executar:
        assert registrar.call_count == 2
        assert all(c.args[0] == fabrica.return_value for c in registrar.call_args_list)
        fabrica.return_value.dispose.assert_called_once()
        assert len(diario.read_text().splitlines()) == 2
    else:
        fabrica.assert_not_called()
        registrar.assert_not_called()
        assert not diario.exists()
        assert not destino.exists()


def test_promover_falha_com_relatorio_e_preserva_origem(tmp_path: Path) -> None:
    lote = tmp_path / "lote"
    pasta = lote / "t123/bronze/p"
    pasta.mkdir(parents=True)
    (pasta / "capture.json").write_text(json.dumps({"sha256": "0" * 64, "bytes": 2}))
    (pasta / "values.json").write_bytes(b"[]")
    resultado = CliRunner().invoke(
        app, ["bronze", "promover", "--lote", str(lote), "--destino", str(tmp_path / "bronze")]
    )
    assert resultado.exit_code == 1
    assert json.loads(resultado.output)["total"]["erros"] == 1
    assert (pasta / "values.json").read_bytes() == b"[]"
