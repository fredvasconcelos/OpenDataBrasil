#!/usr/bin/env python3
"""Compara respostas de duas instâncias da API e grava consultas.csv e resumo.json.

Use --antes e --depois com as bases até /api/v1 e --kpis com um ID por linha.
Cada par usa os mesmos parâmetros, escolhidos pela ficha da API anterior.
Os tempos incluem a transferência do corpo e refletem o estado do cache das instâncias.
"""

import argparse
import csv
import json
from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
from http import HTTPStatus
from http.client import HTTPException
from pathlib import Path
from time import perf_counter
from typing import Any
from urllib.error import HTTPError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import Request, urlopen

# Provenance em odb_api.schemas e kpis.provenance. Nenhum campo de tempo de
# execução é serializado nessas rotas. Períodos e datas de fonte são dados.
CAMPOS_IGNORADOS = ("provenance.release_id", "provenance.tables[].delta_version")


def normalizar(corpo: dict[str, Any]) -> bytes:
    """Ordena chaves e retira apenas os identificadores de versão da proveniência."""
    dados = corpo.copy()
    if isinstance(proveniencia := dados.get("provenance"), dict):
        proveniencia = proveniencia.copy()
        dados["provenance"] = proveniencia
        proveniencia.pop("release_id", None)
        if isinstance(tabelas := proveniencia.get("tables"), list):
            proveniencia["tables"] = [
                {chave: valor for chave, valor in tabela.items() if chave != "delta_version"}
                if isinstance(tabela, dict)
                else tabela
                for tabela in tabelas
            ]
    return json.dumps(dados, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode(
        "utf-8"
    )


@dataclass(frozen=True)
class Resposta:
    status: int | None
    ms: float
    corpo: dict[str, Any] | None = None
    erro: str = ""

    def hash(self) -> str:
        return sha256(normalizar(self.corpo)).hexdigest() if self.corpo is not None else ""


def consultar(base: str, caminho: str) -> Resposta:
    inicio = perf_counter()
    status = None
    try:
        # A CLI valida o esquema HTTP(S) da base fornecida pelo operador.
        requisicao = Request(  # noqa: S310
            base + caminho,
            headers={"Accept": "application/json", "User-Agent": "odb-equivalencia-bot"},
        )
        with urlopen(requisicao, timeout=60) as resposta:  # noqa: S310
            status = resposta.status
            bruto = resposta.read()
        ms = (perf_counter() - inicio) * 1000
        corpo = json.loads(bruto)
        if not isinstance(corpo, dict):
            return Resposta(status, ms, erro="Esperava um objeto JSON na resposta")
        return Resposta(status, ms, corpo)
    except HTTPError as exc:
        exc.close()
        return Resposta(exc.code, (perf_counter() - inicio) * 1000, erro=f"HTTP {exc.code}")
    except (OSError, HTTPException, ValueError) as exc:
        return Resposta(status, (perf_counter() - inicio) * 1000, erro=str(exc))


def comparar(antes: Resposta, depois: Resposta) -> dict[str, str | int | None]:
    hash_antes, hash_depois = antes.hash(), depois.hash()
    if (
        antes.status != HTTPStatus.OK
        or depois.status != HTTPStatus.OK
        or not (hash_antes and hash_depois)
    ):
        resultado = "erro"
    else:
        resultado = "igual" if hash_antes == hash_depois else "diferente"
    return {
        "status_antes": antes.status,
        "status_depois": depois.status,
        "ms_antes": f"{antes.ms:.3f}",
        "ms_depois": f"{depois.ms:.3f}",
        "sha256_antes": hash_antes,
        "sha256_depois": hash_depois,
        "resultado": resultado,
        "erro_antes": antes.erro,
        "erro_depois": depois.erro,
    }


def consultas_da_ficha(ficha: dict[str, Any]) -> dict[str, dict[str, str]]:
    """Segue a escada no mapa e pivot e usa São Paulo como UF fixa para o detalhe."""
    niveis = ficha["levels"]
    niveis_mapa = ficha["map_levels"]
    por_nivel = ficha["periods_by_level"]
    periodos = ficha["periods"]
    # Assim como na API, níveis derivados podem usar os períodos gerais do KPI.
    candidatos = [nivel for nivel in (niveis_mapa or niveis) if por_nivel.get(nivel, periodos)]
    if not candidatos:
        raise ValueError("Ficha sem nível com período para mapa e pivot")
    nivel = "regiao" if "regiao" in candidatos else candidatos[0]
    ultimo = por_nivel.get(nivel, periodos)[-1]
    consultas = {
        "map": {"level": nivel, "period": ultimo},
        "series": {"geography": "brasil:1"},
        "pivot": {"level": nivel, "rows": "territorio", "cols": "periodo", "periods": ultimo},
    }
    if "uf" in niveis and (periodos_uf := por_nivel.get("uf", periodos)):
        for dim in ficha["dimensions"]:
            if not dim["levels"] or "uf" in dim["levels"]:
                consultas["detail"] = {
                    "geography": "uf:35",
                    "dimensions": dim["classification_id"],
                    "period": periodos_uf[-1],
                }
                break
    return consultas


def conferir(antes: str, depois: str, kpis: list[str], saida: Path) -> int:
    saida.mkdir(parents=True, exist_ok=True)
    contagem = Counter({"igual": 0, "diferente": 0, "erro": 0})
    campos = [
        "kpi",
        "rota",
        "caminho",
        "status_antes",
        "status_depois",
        "ms_antes",
        "ms_depois",
        "sha256_antes",
        "sha256_depois",
        "resultado",
        "erro_antes",
        "erro_depois",
    ]
    with (saida / "consultas.csv").open("w", newline="", encoding="utf-8") as arquivo:
        csv_saida = csv.DictWriter(arquivo, fieldnames=campos)
        csv_saida.writeheader()
        for kpi in kpis:
            caminho = f"/kpis/{quote(kpi, safe='')}"
            ficha = consultar(antes, caminho)
            ficha_depois = consultar(depois, caminho)
            comparacao = comparar(ficha, ficha_depois)
            consultas = {}
            if ficha.status == HTTPStatus.OK and ficha.corpo is not None:
                try:
                    consultas = consultas_da_ficha(ficha.corpo)
                except (KeyError, TypeError, AttributeError, ValueError) as exc:
                    comparacao["resultado"] = "erro"
                    comparacao["erro_antes"] = f"Ficha inutilizável: {exc}"
            csv_saida.writerow({"kpi": kpi, "rota": "kpi", "caminho": caminho, **comparacao})
            contagem[str(comparacao["resultado"])] += 1
            for rota, parametros in consultas.items():
                url = f"{caminho}/{rota}?{urlencode(parametros)}"
                comparacao = comparar(consultar(antes, url), consultar(depois, url))
                csv_saida.writerow({"kpi": kpi, "rota": rota, "caminho": url, **comparacao})
                contagem[str(comparacao["resultado"])] += 1

    resumo = {
        "kpis": len(kpis),
        "consultas": contagem.total(),
        **contagem,
        "campos_ignorados": CAMPOS_IGNORADOS,
    }
    (saida / "resumo.json").write_text(
        json.dumps(resumo, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return int(bool(contagem["diferente"] or contagem["erro"]))


def base_http(texto: str) -> str:
    url = urlsplit(texto)
    if url.scheme not in {"http", "https"} or not url.netloc or url.query or url.fragment:
        raise argparse.ArgumentTypeError("Use uma base HTTP(S) sem parâmetros nem fragmento")
    return texto.rstrip("/")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--antes", required=True, type=base_http)
    parser.add_argument("--depois", required=True, type=base_http)
    parser.add_argument("--kpis", required=True, type=Path)
    parser.add_argument("--saida", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        kpis = [linha.strip() for linha in args.kpis.read_text(encoding="utf-8").splitlines()]
        kpis = list(dict.fromkeys(filter(None, kpis)))
        if not kpis:
            parser.error("A lista de KPIs está vazia")
        return conferir(args.antes, args.depois, kpis, args.saida)
    except (OSError, UnicodeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())
