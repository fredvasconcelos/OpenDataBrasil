#!/usr/bin/env python3
"""Recorta métricas da Vitrine por degrau de uma escada do k6 (``escada.js``).

Uso, com o túnel SSH do runbook da Vitrine expondo o Prometheus em ``localhost:9092``::

    ssh -f -N -L 9092:localhost:9091 "$ODB_VITRINE_HOST"
    python3 -I tests/performance/k6/patamares.py --t0 <epoch do início da escada> \\
        --alvos 4,8,12,16,25,35,50,70,100,150,200 --plato 75 --saida patamares.json

Cada degrau do ``escada.js`` tem ``--rampa`` segundos de subida e ``--plato`` segundos de
platô; mede-se do primeiro terço ao fim do platô, com amostras a cada 15 s. Os contêineres
são somados por serviço (``odb-vitrine-portal-1``, ``-2``...), então a análise vale também
com réplicas. O histograma do Caddy termina em 10 s: um p95 de 10000 ms quer dizer "10 s ou
mais" (saturado); o valor real vem do resumo do k6.

Com ``--csv escada.csv.gz``, usa-se a rampa e o platô inteiros de cada degrau, em
intervalos [início, fim) pelo timestamp da resposta. Informe em ``--t0`` o início do
cenário, depois do setup. O setup e as amostras fora dos degraus aparecem em linhas
próprias, quando presentes. CSVs anteriores à métrica de origem agrupam os 503 em
``outro_503``. Falhas reais incluem todos os 5xx (inclusive API ocupada) e o status 0.
"""

from __future__ import annotations

import argparse
import csv
import gzip
import json
import math
import sys
import time
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import parse_qsl


def _ctr(servico: str) -> str:
    return f'name=~"odb-vitrine-{servico}-[0-9]+"'


def _p(q: float, metrica: str) -> str:
    return f"1000 * histogram_quantile({q}, sum by (le) (rate({metrica}_bucket[1m])))"


def _cpu(servico: str) -> str:
    return f"100 * sum(rate(container_cpu_usage_seconds_total{{{_ctr(servico)}}}[1m]))"


def _estrangulado(servico: str) -> str:
    return (
        f"100 * sum(rate(container_cpu_cfs_throttled_periods_total{{{_ctr(servico)}}}[1m]))"
        f" / sum(rate(container_cpu_cfs_periods_total{{{_ctr(servico)}}}[1m]))"
    )


CONSULTAS = {
    "rps": "sum(rate(caddy_http_requests_total[1m]))",
    "p95_e2e_ms": _p(0.95, "caddy_http_request_duration_seconds"),
    "p99_e2e_ms": _p(0.99, "caddy_http_request_duration_seconds"),
    "p95_api_ms": _p(0.95, "http_server_request_duration_seconds"),
    "p95_duckdb_ms": _p(0.95, "odb_duckdb_query_duration_seconds"),
    "5xx_por_s": 'sum(rate(caddy_http_requests_total{code=~"5.."}[1m])) or vector(0)',
    "em_voo": "sum(caddy_http_requests_in_flight)",
    "cpu_api_pct": _cpu("api"),
    "cpu_portal_pct": _cpu("portal"),
    "cpu_caddy_pct": _cpu("caddy"),
    "portal_estrangulado_pct": _estrangulado("portal"),
    "api_estrangulada_pct": _estrangulado("api"),
    "mem_api_mib": f"sum(container_memory_working_set_bytes{{{_ctr('api')}}}) / 1048576",
    "load1": "node_load1",
    "temp_c": "max(node_hwmon_temp_celsius)",
}


def _valor(prom: str, expr: str, instante: float) -> float:
    url = f"{prom}/api/v1/query?" + urllib.parse.urlencode({"query": expr, "time": instante})
    with urllib.request.urlopen(url, timeout=15) as resp:  # noqa: S310 - URL do túnel local
        resultado = json.load(resp)["data"]["result"]
    return float(resultado[0]["value"][1]) if resultado else math.nan


def _media(prom: str, expr: str, inicio: float, fim: float) -> float:
    valores = []
    t = inicio
    while t <= fim:
        v = _valor(prom, expr, t)
        if not math.isnan(v):
            valores.append(v)
        t += 15
    return sum(valores) / len(valores) if valores else math.nan


COLUNAS_CSV = (
    "requisicoes",
    "2xx",
    "recusas_esperadas",
    "caddy_indisponivel",
    "api_ocupada",
    "outro_503",
    "falhas_reais",
)


def _ler_csv(
    caminho: Path, t0: int, alvos: list[int], duracao: int
) -> list[tuple[int | str, Counter[str]]]:
    status_por_degrau: dict[int, Counter[int]] = defaultdict(Counter)
    origens_por_degrau: dict[int, Counter[str]] = defaultdict(Counter)
    abrir = gzip.open if caminho.suffix == ".gz" else open
    with abrir(caminho, "rt", encoding="utf-8", newline="") as arquivo:
        leitor = csv.DictReader(arquivo)
        campos = {"metric_name", "timestamp", "metric_value", "status", "extra_tags"}
        if not campos.issubset(leitor.fieldnames or ()):
            raise ValueError("colunas obrigatórias do CSV do k6 ausentes")
        for amostra in leitor:
            metrica = amostra["metric_name"]
            if metrica not in {"http_reqs", "resposta_503"}:
                continue
            if amostra.get("group") == "::setup":
                degrau = -2
            else:
                deslocamento = int(amostra["timestamp"]) - t0
                degrau = min(max(deslocamento // duracao, -1), len(alvos))
            valor = float(amostra["metric_value"])
            if not valor.is_integer() or valor < 0:
                raise ValueError(f"contagem inválida na linha {leitor.line_num}")
            if metrica == "http_reqs":
                status_por_degrau[degrau][int(amostra["status"])] += int(valor)
            else:
                origem = dict(parse_qsl(amostra["extra_tags"])).get("origem_503", "outro_503")
                origens_por_degrau[degrau][origem] += int(valor)

    linhas: list[tuple[int | str, Counter[str]]] = []
    rotulos: list[int | str] = ["setup", "antes_dos_degraus", *alvos, "apos_os_degraus"]
    for degrau in sorted(status_por_degrau.keys() | origens_por_degrau.keys()):
        rotulo = rotulos[degrau + 2]
        status = status_por_degrau[degrau]
        origens = origens_por_degrau[degrau]
        if origens.total() > status[503]:
            # A métrica do JS é emitida depois da nativa e pode cruzar a borda da janela.
            print(f"Aviso: amostras de origem 503 divergentes no degrau {rotulo}.", file=sys.stderr)
            origens.clear()
        linhas.append(
            (
                rotulo,
                Counter(
                    {
                        "requisicoes": status.total(),
                        "2xx": sum(n for codigo, n in status.items() if 200 <= codigo < 300),
                        "recusas_esperadas": status[422] + status[413],
                        "caddy_indisponivel": origens["caddy_indisponivel"],
                        "api_ocupada": origens["api_ocupada"],
                        "outro_503": status[503]
                        - origens["caddy_indisponivel"]
                        - origens["api_ocupada"],
                        "falhas_reais": status[0]
                        + sum(n for codigo, n in status.items() if codigo >= 500),
                    }
                ),
            )
        )
    return linhas


def _relatorio_csv(
    caminho: Path, t0: int, alvos: list[int], duracao: int
) -> list[dict[str, int | str]]:
    linhas = _ler_csv(caminho, t0, alvos, duracao)
    total: Counter[str] = Counter()
    for _, contagens in linhas:
        total.update(contagens)
    print("usuarios\t" + "\t".join(COLUNAS_CSV))
    for rotulo, contagens in [*linhas, ("total", total)]:
        print(f"{rotulo}\t" + "\t".join(str(contagens[k]) for k in COLUNAS_CSV))
    return [{"usuarios": rotulo, **contagens} for rotulo, contagens in linhas]


def _relatorio_prom(a: argparse.Namespace, alvos: list[int]) -> list[dict[str, float]]:
    linhas: list[dict[str, float]] = []
    cursor = a.t0
    print("usuarios\t" + "\t".join(CONSULTAS))
    for alvo in alvos:
        cursor += a.rampa
        inicio, fim = cursor + a.plato // 3, cursor + a.plato
        cursor += a.plato
        if inicio > time.time():
            break  # a escada não chegou aqui (ou abortou)
        linha: dict[str, float] = {"usuarios": alvo}
        for nome, expr in CONSULTAS.items():
            linha[nome] = round(_media(a.prom, expr, inicio, fim), 2)
        linhas.append(linha)
        print("\t".join(str(linha[k]) for k in ("usuarios", *CONSULTAS)), flush=True)
    return linhas


def main() -> None:
    """Imprime uma linha por degrau e grava o JSON."""
    args = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    args.add_argument("--prom", default="http://localhost:9092")
    args.add_argument("--csv", type=Path, help="CSV do k6, simples ou compactado em gzip")
    args.add_argument("--t0", type=int, required=True, help="epoch do início da escada")
    args.add_argument("--alvos", required=True, help="usuários por degrau, ex.: 4,8,12")
    args.add_argument("--rampa", type=int, default=30)
    args.add_argument("--plato", type=int, default=120)
    args.add_argument("--saida", default="patamares.json")
    a = args.parse_args()

    alvos = [int(x) for x in a.alvos.split(",")]
    linhas: list[dict[str, float]] | list[dict[str, int | str]]
    if a.csv is None:
        linhas = _relatorio_prom(a, alvos)
    else:
        if a.rampa < 0 or a.plato <= 0:
            args.error("a rampa deve ser não negativa e o platô deve ser positivo")
        try:
            linhas = _relatorio_csv(a.csv, a.t0, alvos, a.rampa + a.plato)
        except (ValueError, OSError, EOFError) as erro:
            args.error(f"erro ao ler o CSV do k6: {erro}")
    with open(a.saida, "w", encoding="utf-8") as f:
        json.dump(linhas, f, indent=1)


if __name__ == "__main__":
    main()
