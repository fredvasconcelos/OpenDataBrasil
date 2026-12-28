"""Consulte o OpenDataBrasil com Python 3.10+ e a biblioteca padrão."""

import argparse
import csv
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from http import HTTPStatus
from pathlib import Path
from typing import Any

API_BASE = "https://api.opendatabrasil.org"
LIMITE_PAGINA = 10_000
MAX_REPETICOES = 3
ESPERA_MAXIMA = 120
CAMPOS_TABELA = (
    "geography_key",
    "name",
    "uf_abbreviation",
    "coluna",
    "rotulo",
    "periodo",
    "value",
    "status",
    "unit",
    "kpi_id",
    "level",
)
FILTROS_TABELA = frozenset(
    {
        "period",
        "within",
        "dimensions",
        "categories",
        "periods",
        "accumulate",
        "sort",
        "order",
        "grain",
        "correction",
    }
)


class ODBError(RuntimeError):
    """Indica falha ao consultar a API do OpenDataBrasil."""


def _espera(retry_after: str | None) -> float:
    """Converta Retry-After em segundos, com um segundo como padrão."""
    if retry_after is None:
        return 1
    try:
        return max(0, int(retry_after))
    except ValueError:
        try:
            data = parsedate_to_datetime(retry_after)
        except ValueError:
            return 1
        if data.tzinfo is None:
            # timezone.utc está disponível no Python 3.10.
            data = data.replace(tzinfo=timezone.utc)  # noqa: UP017
        return max(0, (data - datetime.now(data.tzinfo)).total_seconds())


def _requisitar(caminho: str, dados: bytes | None = None) -> bytes:
    """Envie uma requisição autenticada, com até três repetições em caso de 429 ou 503."""
    chave = os.environ.get("ODB_CHAVE")
    if not chave:
        raise ODBError("Defina a variável de ambiente ODB_CHAVE com sua chave da API.")
    base = os.environ.get("ODB_API_BASE", API_BASE).rstrip("/")
    endereco = urllib.parse.urlsplit(base)
    if not endereco.hostname or (
        endereco.scheme != "https"
        and not (endereco.scheme == "http" and endereco.hostname in {"localhost", "127.0.0.1"})
    ):
        raise ODBError("ODB_API_BASE deve usar HTTPS. HTTP só é aceito em localhost ou 127.0.0.1.")
    cabecalhos = {"Content-Type": "application/json"} if dados is not None else {}
    pedido = urllib.request.Request(base + caminho, data=dados, headers=cabecalhos)  # noqa: S310
    # O urllib não encaminha este cabeçalho em redirecionamentos.
    pedido.add_unredirected_header("Authorization", f"Bearer {chave}")

    for repeticao in range(MAX_REPETICOES + 1):
        try:
            with urllib.request.urlopen(pedido, timeout=60) as resposta:  # noqa: S310
                return resposta.read()
        except urllib.error.HTTPError as exc:
            with exc:
                temporario = exc.code in (
                    HTTPStatus.TOO_MANY_REQUESTS,
                    HTTPStatus.SERVICE_UNAVAILABLE,
                )
                espera = 0.0
                if temporario:
                    espera = _espera(exc.headers.get("Retry-After"))
                    if espera > ESPERA_MAXIMA:
                        raise ODBError(
                            "Limite diário atingido. A quota renova à meia-noite, "
                            f"no horário de São Paulo (em cerca de {espera:.0f} s)."
                        ) from None
                if not temporario or repeticao == MAX_REPETICOES:
                    try:
                        erro = json.load(exc)["error"]
                        mensagem = f"Erro da API ({erro['code']}) — {erro['message']}"
                    except (ValueError, KeyError, TypeError):
                        mensagem = f"A API retornou o erro HTTP {exc.code}."
                    raise ODBError(mensagem) from None
            time.sleep(espera)
        except (urllib.error.URLError, TimeoutError) as exc:
            raise ODBError(f"Falha ao conectar à API — {exc}") from exc
    raise AssertionError("O laço de tentativas deveria retornar ou lançar um erro.")


def tabela(kpi_id: str, nivel: str, **filtros: Any) -> list[dict[str, Any]]:
    """Retorne uma linha por território e coluna. Use filtros como period e within.

    Passe dimensions, categories ou periods como lista ou texto separado por vírgulas.
    A função controla limit e offset. O parâmetro locate é reservado a consultas de uma página.
    """
    desconhecidos = filtros.keys() - FILTROS_TABELA
    if desconhecidos:
        nomes = ", ".join(sorted(desconhecidos))
        raise ODBError(f"Filtros incompatíveis com a paginação da tabela — {nomes}.")
    consulta = {nome: valor for nome, valor in filtros.items() if valor is not None}
    caminho = f"/api/v1/kpis/{urllib.parse.quote(kpi_id, safe='')}/table"

    linhas: list[dict[str, Any]] = []
    offset = 0
    while True:
        consulta.update(level=nivel, limit=LIMITE_PAGINA, offset=offset)
        query = urllib.parse.urlencode(consulta, doseq=True)
        pagina = json.loads(_requisitar(f"{caminho}?{query}"))
        territorios = pagina["rows"]
        for territorio in territorios:
            for coluna in pagina["columns"]:
                celula = territorio["cells"].get(coluna["key"], {})
                linhas.append(
                    {
                        "geography_key": territorio["geography_key"],
                        "name": territorio["name"],
                        "uf_abbreviation": territorio["uf_abbreviation"],
                        "coluna": coluna["key"],
                        "rotulo": coluna["label"],
                        "periodo": coluna.get("period") or pagina["period"],
                        "value": celula.get("value"),
                        "status": celula.get("status"),
                        "unit": pagina["unit"],
                        "kpi_id": pagina["kpi_id"],
                        "level": pagina["level"],
                    }
                )
        # total_rows conta territórios, mesmo quando cada território gera várias linhas.
        offset += len(territorios)
        if offset >= pagina["total_rows"]:
            return linhas
        if not territorios:
            raise ODBError("A API deixou de retornar linhas antes do total informado.")


def _exportacao(kpi_id: str, corpo: Mapping[str, Any], formato: str) -> bytes:
    """Retorne o conteúdo da exportação no formato pedido."""
    dados = json.dumps({**corpo, "kpi_id": kpi_id, "format": formato}).encode("utf-8")
    return _requisitar("/api/v1/exports", dados)


def exportar(kpi_id: str, corpo: Mapping[str, Any], formato: str, destino: str | Path) -> None:
    """Grave a exportação no destino. Inclua level no corpo, por exemplo, {"level": "uf"}.

    Formatos disponíveis: xlsx, parquet, json, csv e bi. Use extensão .zip para csv e bi.
    """
    Path(destino).write_bytes(_exportacao(kpi_id, corpo, formato))


def _main() -> None:
    """Mostre a mesma tabela longa em JSON ou CSV."""
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog="JSON e CSV consultam o nível informado e o último período disponível.",
    )
    parser.add_argument("kpi", help="Identificador do KPI, por exemplo populacao_estimada.")
    parser.add_argument("nivel", help="Nível territorial, por exemplo uf.")
    parser.add_argument(
        "--csv", type=Path, metavar="SAÍDA", help="Salve a tabela longa em CSV no arquivo indicado."
    )
    args = parser.parse_args()
    try:
        linhas = tabela(args.kpi, args.nivel)
        if args.csv is None:
            print(json.dumps(linhas, ensure_ascii=False, indent=2))
        else:
            with args.csv.open("w", encoding="utf-8-sig", newline="") as destino:
                escritor = csv.DictWriter(destino, fieldnames=CAMPOS_TABELA)
                escritor.writeheader()
                escritor.writerows(linhas)
    except (ODBError, OSError, ValueError, KeyError) as exc:
        parser.exit(1, f"Falha na consulta ou gravação — {exc}\n")


if __name__ == "__main__":
    _main()
