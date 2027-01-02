import gzip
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


def test_comandos_de_backup_gravam_conferem_e_restauram(tmp_path: Path) -> None:
    origem = tmp_path / "bronze" / "cgu"
    origem.mkdir(parents=True)
    (origem / "a.zip").write_bytes(b"conteudo")
    externo = tmp_path / "externo"
    externo.mkdir()
    runner = CliRunner()
    base = ["bronze", "backup-gravar", "--raiz", f"bronze={tmp_path / 'bronze'}"]
    base += ["--destino", str(externo), "--nome", "b5"]

    ensaio = runner.invoke(app, base)
    assert ensaio.exit_code == 0, ensaio.output
    assert json.loads(ensaio.output)["executado"] is False
    assert not (externo / "b5").exists()

    gravado = runner.invoke(app, [*base, "--executar"])
    assert gravado.exit_code == 0, gravado.output
    assert json.loads(gravado.output)["arquivos"] == 1

    esperados = tmp_path / "esperados.jsonl"
    nome = "bronze/cgu/a.zip"
    esperados.write_text(
        json.dumps({"nome": nome, "sha256": sha256(b"conteudo").hexdigest()})
        + "\n"
        + json.dumps({"nome": "bronze/cgu/b.zip", "sha256": "0" * 64})
        + "\n"
    )
    conjunto = str(externo / "b5")
    conferido = runner.invoke(app, ["bronze", "backup-conferir", "--conjunto", conjunto])
    assert conferido.exit_code == 0, conferido.output
    assert json.loads(conferido.output)["ok"] is True
    com_esperados = runner.invoke(
        app, ["bronze", "backup-conferir", "--conjunto", conjunto, "--esperados", str(esperados)]
    )
    assert com_esperados.exit_code == 1
    assert json.loads(com_esperados.output)["esperados"]["ausentes"] == ["bronze/cgu/b.zip"]

    alvo = tmp_path / "restaurado"
    restaurado = runner.invoke(
        app,
        [
            "bronze",
            "backup-restaurar",
            "--conjunto",
            conjunto,
            "--prefixo",
            "bronze/",
            "--alvo",
            str(alvo),
        ],
    )
    assert restaurado.exit_code == 0, restaurado.output
    assert (alvo / nome).read_bytes() == b"conteudo"

    repetido = runner.invoke(app, [*base, "--executar"])
    assert repetido.exit_code == 1
    assert "já existe" in repetido.output


def test_backup_recusa_raiz_mal_formada(tmp_path: Path) -> None:
    resultado = CliRunner().invoke(
        app,
        [
            "bronze",
            "backup-gravar",
            "--raiz",
            str(tmp_path),
            "--destino",
            str(tmp_path),
            "--nome",
            "b5",
        ],
    )
    assert resultado.exit_code != 0


def test_comprimir_e_conferir_volume_cli(tmp_path: Path) -> None:
    raiz = tmp_path / "bronze"
    raiz.mkdir()
    conteudo = b'[{"V": "10"}]\n'
    arquivo = raiz / "dados.json"
    arquivo.write_bytes(conteudo)
    sha = sha256(conteudo).hexdigest()
    lista = tmp_path / "lista.jsonl"
    lista.write_text(
        json.dumps({"storage_uri": arquivo.as_uri(), "sha256": sha, "bytes": len(conteudo)}) + "\n"
    )
    diario = tmp_path / "diario.jsonl"
    runner = CliRunner()

    sem_diario = runner.invoke(
        app, ["bronze", "comprimir", "--lista", str(lista), "--raiz", str(raiz), "--executar"]
    )
    assert sem_diario.exit_code != 0

    ensaio = runner.invoke(app, ["bronze", "comprimir", "--lista", str(lista), "--raiz", str(raiz)])
    assert ensaio.exit_code == 0, ensaio.output
    assert json.loads(ensaio.output)["por_estado"]["ensaio"] == 1
    assert arquivo.is_file()

    execucao = runner.invoke(
        app,
        [
            "bronze",
            "comprimir",
            "--lista",
            str(lista),
            "--raiz",
            str(raiz),
            "--diario",
            str(diario),
            "--executar",
        ],
    )
    assert execucao.exit_code == 0, execucao.output
    assert json.loads(execucao.output)["por_estado"]["comprimido"] == 1
    assert not arquivo.exists()
    assert gzip.decompress(raiz.joinpath("dados.json.gz").read_bytes()) == conteudo

    somas = tmp_path / "somas.txt"
    somas.write_text(f"{sha}  dados.json\n")
    conferencia = runner.invoke(
        app, ["bronze", "conferir-volume", "--lista", str(somas), "--raiz", str(raiz)]
    )
    assert conferencia.exit_code == 0, conferencia.output
    assert json.loads(conferencia.output)["conferidos"] == 1
    assert json.loads(conferencia.output)["ok"] is True

    somas_ruins = tmp_path / "somas_ruins.txt"
    somas_ruins.write_text(f"{'0' * 64}  dados.json\n{sha}  falta.json\n")
    falha = runner.invoke(
        app, ["bronze", "conferir-volume", "--lista", str(somas_ruins), "--raiz", str(raiz)]
    )
    assert falha.exit_code == 1
    resumo = json.loads(falha.output)
    assert resumo["divergentes"] == 1
    assert resumo["ausentes"] == 1
    assert resumo["ok"] is False
