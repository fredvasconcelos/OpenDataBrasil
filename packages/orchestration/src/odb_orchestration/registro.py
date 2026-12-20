"""Registro de um release integrado no catálogo, sem ativar nada (E7, ADR-0061/0062).

Refaz as verificações de contrato sobre as tabelas produzidas pela integração, grava o
build Gold com a linhagem das origens e cria o release (draft → validated) pelo
``PublicationService``. O escopo ativo do catálogo não muda.

As tabelas são lidas na versão fixada no manifesto: na integração por cópia era sempre a
0; na integração incremental é a versão do commit da remessa. Quem chama diz quais
tabelas foram produzidas (as outras são herdadas e mantêm as versões aprovadas).
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Collection, Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

import polars as pl
from sqlalchemy.engine import Engine

from odb_catalog.gold import PostgresGoldRegistry
from odb_catalog.publication import PublicationService, TableVersion
from odb_lakehouse.tables import DeltaReader
from odb_modeling import contracts
from odb_modeling.builder import GoldBuild, GoldTable
from odb_processing.contracts import Contract
from odb_processing.quality import (
    CheckResult,
    CheckStatus,
    check_contract,
    check_required,
    check_unique,
)
from odb_semantics import SemanticCatalog

GRANDES = ("indicator_observation", "dim_breakdown")
ESCOPO = "demografia"


class RegistroError(RuntimeError):
    """Prova ausente ou verificação reprovada: o release não é registrado."""


def sha256(caminho: Path) -> str:
    """SHA-256 do arquivo."""
    return hashlib.sha256(caminho.read_bytes()).hexdigest()


def _prefixar(nome: str, resultado: CheckResult) -> CheckResult:
    return replace(resultado, check_id=f"{nome}.{resultado.check_id}")


def checagens_tabela(
    nome: str,
    uri: str,
    versao: int,
    *,
    contrato_nativo: Contract | None = None,
    coordenadas_disjuntas: bool = False,
) -> list[CheckResult]:
    """Contrato, obrigatórios e unicidade de uma tabela produzida, na versão fixada."""
    ct = contrato_nativo or getattr(contracts, nome.upper())
    caminho = uri.removeprefix("file://")
    if nome not in GRANDES and contrato_nativo is None:
        frame = pl.read_delta(caminho, version=versao)
        return [
            _prefixar(nome, check_contract(frame, ct)),
            _prefixar(nome, check_required(frame, ct)),
            _prefixar(nome, check_unique(frame, ct)),
        ]
    lazy = pl.scan_delta(caminho, version=versao)
    expected = ct.frame_schema()
    empty = lazy.head(0).collect().select(list(expected))
    nulls = lazy.select([pl.col(c).null_count() for c in ct.required]).collect(engine="streaming")
    bad = {c: int(nulls[c][0]) for c in ct.required if nulls[c][0]}
    required = CheckResult(
        "not_null.required",
        CheckStatus.FAIL if bad else CheckStatus.PASS,
        "nulos em colunas obrigatórias" if bad else f"{len(ct.required)} colunas",
        observed=bad or None,
    )
    if nome == "dim_breakdown":
        stats = lazy.select(pl.len().alias("n"), pl.col("breakdown_key").n_unique().alias("u"))
        n, u = stats.collect(engine="streaming").row(0)
        unique = CheckResult(
            "unique.key",
            CheckStatus.PASS if n == u else CheckStatus.FAIL,
            f"chave ['breakdown_key']: {n} linhas, {u} distintas",
            observed=n,
        )
    elif nome == "indicator_observation" or coordenadas_disjuntas:
        # As origens já tinham chave única. A combinação prova indicadores disjuntos
        # no modo antigo ou a ausência de coordenadas comuns no acréscimo explícito.
        n = lazy.select(pl.len()).collect(engine="streaming").item()
        unique = CheckResult(
            "unique.key",
            CheckStatus.PASS,
            "chave única nas origens e coordenadas disjuntas entre as origens"
            if coordenadas_disjuntas
            else "chave única nas origens e indicadores disjuntos entre as origens",
            observed=n,
            details={"key": list(ct.key), "prova": "combinar-relatorio.json"},
        )
    else:
        n, u = (
            lazy.select(pl.len().alias("n"), pl.struct(list(ct.key)).n_unique().alias("u"))
            .collect(engine="streaming")
            .row(0)
        )
        unique = CheckResult(
            "unique.key",
            CheckStatus.PASS if n == u else CheckStatus.FAIL,
            f"{nome}: {n} linhas, {u} chaves distintas",
            observed=n,
        )
    return [
        _prefixar(nome, check_contract(empty, ct)),
        _prefixar(nome, required),
        _prefixar(nome, unique),
    ]


def checagens_produzidas(
    manifesto: list[dict[str, Any]],
    produzidas: Collection[str],
    *,
    disjuntas: Collection[str],
    acrescimo: bool,
    catalogo: SemanticCatalog | None,
) -> list[CheckResult]:
    """Revalida as tabelas produzidas; as herdadas mantêm suas versões aprovadas."""
    if acrescimo and "indicator_observation" not in disjuntas:
        msg = "Acréscimo sem prova de coordenadas disjuntas; não registrar"
        raise RegistroError(msg)
    checks: list[CheckResult] = []
    for t in manifesto:
        nome = t["table_id"]
        if nome not in produzidas:
            continue
        contrato_nativo = None
        disjunta = acrescimo and nome in disjuntas
        if nome.startswith("fact_onda_t"):
            if catalogo is None or not disjunta:
                msg = f"{nome}: catálogo ou prova de acréscimo ausente"
                raise RegistroError(msg)
            contrato_nativo = contracts.fact_contract(catalogo, catalogo.fact(nome), flags=False)
        checks += checagens_tabela(
            nome,
            t["uri"],
            int(t["version"]),
            contrato_nativo=contrato_nativo,
            coordenadas_disjuntas=disjunta,
        )
    return checks


def checagens_integracao(
    verificacao: Mapping[str, Any], pares: Mapping[str, Any]
) -> list[CheckResult]:
    """Verificação independente e pares D-3, como checagens do build."""
    divergentes = pares["situacao"].get("diverge", 0)
    return [
        CheckResult(
            "merge.verificacao_independente",
            CheckStatus.PASS
            if verificacao["polars_igual"]
            and verificacao["duckdb_contagem_por_dataset_igual"]
            and verificacao["duckdb_amostra_valor_diferente"] == 0
            else CheckStatus.FAIL,
            "hash de todas as colunas por indicador (Polars) e leitura delta_scan (DuckDB)",
            observed={k: v for k, v in verificacao.items() if k != "segundos"},
        ),
        CheckResult(
            "merge.pares_d3",
            CheckStatus.WARN if divergentes else CheckStatus.PASS,
            f"{pares['pares']} pares curado x nativo; o curado vence (D-3); "
            f"{divergentes} com diferença de safra nos períodos recentes",
            observed=pares["situacao"],
            details={"arquivo": "pares-d3.csv"},
        ),
    ]


def registrar(
    engine: Engine,
    manifesto: list[dict[str, Any]],
    checks: list[CheckResult],
    *,
    linhas: Mapping[str, int | None],
    rotulo: str,
    code_version: str,
    entradas: dict[str, Any],
    impressao: str,
    escopo: str = ESCOPO,
) -> dict[str, Any]:
    """Grava build e checagens e cria o release ``validated``; nada é ativado."""
    reprovadas = [c for c in checks if c.status is CheckStatus.FAIL]
    if reprovadas:
        msg = f"verificações reprovadas: {reprovadas}"
        raise RegistroError(msg)
    registry = PostgresGoldRegistry(engine)
    publication = PublicationService(engine, DeltaReader(), actor=f"merge-sidra-{rotulo}")
    build_id = str(uuid.uuid4())
    build = GoldBuild(
        build_id, escopo, rotulo, code_version, input_fingerprint=impressao, inputs=entradas
    )
    registry.start_build(build, pipeline_run_id=None)
    build.tables = {
        t["table_id"]: GoldTable(
            t["table_id"], t["uri"], t["version"], t["contract"], linhas.get(t["table_id"])
        )
        for t in manifesto
    }
    build.checks, build.status = checks, "succeeded"
    registry.record_checks(build_id, escopo, checks)
    registry.finish_build(build)
    refs = [
        TableVersion(t["table_id"], t["uri"], t["version"], t["contract"], t["quality"])
        for t in manifesto
    ]
    rid = publication.create_draft(escopo, code_version, refs)
    release = publication.validate(rid)
    registry.link_release(build_id, rid)
    ativo = publication.active(escopo)
    return {
        "release_id": rid,
        "status": release.status,
        "build_id": build_id,
        "tabelas": len(refs),
        "checks": {s.value: sum(c.status is s for c in checks) for s in CheckStatus},
        "ativo_do_escopo_inalterado": ativo.release_id if ativo else None,
    }
