"""Testa o recorte de um CSV do k6 por degrau sem consultar o Prometheus."""

import csv
import gzip
import importlib.util
import json
import sys
from pathlib import Path

import pytest

CAMINHO = Path(__file__).resolve().parents[2] / "performance" / "k6" / "patamares.py"
spec = importlib.util.spec_from_file_location("patamares", CAMINHO)
assert spec is not None
assert spec.loader is not None
patamares = importlib.util.module_from_spec(spec)
spec.loader.exec_module(patamares)


@pytest.mark.parametrize("compactado", [False, True])
def test_recorta_csv_por_degrau(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    compactado: bool,
) -> None:
    caminho = tmp_path / ("escada.csv.gz" if compactado else "escada.csv")
    abrir = gzip.open if compactado else open
    with abrir(caminho, "wt", encoding="utf-8", newline="") as arquivo:
        escritor = csv.writer(arquivo)
        escritor.writerow(
            ("metric_name", "timestamp", "metric_value", "status", "name", "extra_tags", "group")
        )
        escritor.writerows(
            [
                ("http_reqs", 100, "1.000000", 200, "indice", "", "::setup"),
                ("http_reqs", 100, "2.000000", 204, "mapa", "tipo=api", ""),
                ("http_reqs", 102, "1.000000", 503, "mapa", "tipo=api", ""),
                (
                    "resposta_503",
                    102,
                    "1.000000",
                    "",
                    "mapa",
                    "tipo=api&origem_503=caddy_indisponivel",
                    "",
                ),
                ("http_req_duration", 102, "25.000000", 503, "mapa", "tipo=api", ""),
                ("http_reqs", 104, "1.000000", 422, "pivot", "", ""),
                ("http_reqs", 105, "1.000000", 503, "mapa", "", ""),
                ("resposta_503", 105, "1.000000", "", "mapa", "origem_503=api_ocupada", ""),
                ("http_reqs", 106, "1.000000", 503, "mapa", "", ""),
                ("http_reqs", 107, "1.000000", 503, "mapa", "", ""),
                ("resposta_503", 107, "1.000000", "", "mapa", "origem_503=outro_503", ""),
                ("http_reqs", 108, "1.000000", 500, "mapa", "", ""),
                ("http_reqs", 108, "1.000000", 0, "mapa", "", ""),
                ("http_reqs", 109, "1.000000", 413, "mapa", "", ""),
                ("http_reqs", 109, "1.000000", 307, "mapa", "", ""),
                ("http_reqs", 115, "1.000000", 200, "mapa", "", ""),
            ]
        )
    saida = tmp_path / "patamares.json"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "patamares.py",
            "--csv",
            str(caminho),
            "--t0",
            "100",
            "--alvos",
            "4,8,12",
            "--rampa",
            "2",
            "--plato",
            "3",
            "--saida",
            str(saida),
        ],
    )
    patamares.main()

    tabela = capsys.readouterr().out.splitlines()
    assert tabela[1:] == [
        "setup\t1\t1\t0\t0\t0\t0\t0",
        "4\t4\t2\t1\t1\t0\t0\t1",
        "8\t7\t0\t1\t0\t1\t2\t5",
        "apos_os_degraus\t1\t1\t0\t0\t0\t0\t0",
        "total\t13\t4\t2\t1\t1\t2\t6",
    ]
    assert json.loads(saida.read_text(encoding="utf-8"))[2] == {
        "usuarios": 8,
        "requisicoes": 7,
        "2xx": 0,
        "recusas_esperadas": 1,
        "caddy_indisponivel": 0,
        "api_ocupada": 1,
        "outro_503": 2,
        "falhas_reais": 5,
    }
