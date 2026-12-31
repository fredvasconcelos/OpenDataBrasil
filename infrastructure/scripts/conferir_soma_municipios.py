"""Diagnóstico independente e somente leitura da soma dos municípios (ADR-0067).

Lê um release fixado no catálogo PostgreSQL (transação somente leitura) e confere as
tabelas Delta nas versões exatas registradas, imprimindo o resumo com duração, pico de
memória e cobertura. Com ``--prova-adr-0067``, compara a reprodução histórica dos dois
recortes da ADR-0067 com a regra conservadora da etapa 1b.

Uso:
    python infrastructure/scripts/conferir_soma_municipios.py \\
        --release <uuid-do-release> \\
        [--indicador <id> ...] \\
        [--mapear PREFIXO=PASTA ...] \\
        [--lote N] \\
        [--prova-adr-0067] \\
        [--saida caminho.json]
"""

from __future__ import annotations

import argparse
import json
import os
import resource
import sys
import tempfile
import time
import tracemalloc
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict
from pathlib import Path
from typing import Any, Final

from sqlalchemy import create_engine

from odb_catalog.publication import PublicationService, TableVersion
from odb_common.settings import Settings
from odb_orchestration.conferencia_municipios import (
    LOTE_PADRAO,
    NIVEIS_CONFERENCIA,
    ProgressoIndicador,
    ResultadoDetalhadoIndicador,
    conferir_soma_municipios_diagnostico,
)
from odb_semantics.bi import ConferenciaIndicador

RECORTES_ADR_0067: Final[dict[str, tuple[str, ...]]] = {
    "sinesp_homicidio_doloso": ("sexosinesp",),
    "censo_populacao_cor_raca_sexo": ("c2", "c287"),
}


class _SemVerificador:
    """Stub somente leitura: a validação física ocorre no ``scan_delta``."""

    def has_version(self, table_uri: str, version: int) -> bool:
        del table_uri, version
        return True


def analisar_mapeamentos(regras: Sequence[str]) -> list[tuple[str, str]]:
    """Valida e ordena regras ``PREFIXO=PASTA`` do prefixo mais específico ao mais geral."""
    visto: dict[str, str] = {}
    for regra in regras:
        if "=" not in regra:
            msg = f"regra --mapear inválida (esperado PREFIXO=PASTA): {regra!r}"
            raise ValueError(msg)
        prefixo, pasta = regra.split("=", 1)
        if not prefixo or not pasta:
            msg = f"regra --mapear exige prefixo e pasta não vazios: {regra!r}"
            raise ValueError(msg)
        if prefixo in visto and visto[prefixo] != pasta:
            msg = f"mapeamento ambíguo para o prefixo {prefixo!r}"
            raise ValueError(msg)
        visto[prefixo] = pasta
    return sorted(visto.items(), key=lambda par: len(par[0]), reverse=True)


def mapear_uri(uri: str, mapeamentos: Sequence[tuple[str, str]]) -> str:
    """Aplica o prefixo mais específico preservando o caminho relativo."""
    if not mapeamentos:
        return uri
    candidatos = [(prefixo, pasta) for prefixo, pasta in mapeamentos if uri.startswith(prefixo)]
    if not candidatos:
        return uri
    maior = max(len(prefixo) for prefixo, _ in candidatos)
    mais_especificos = [(p, d) for p, d in candidatos if len(p) == maior]
    if len(mais_especificos) > 1:
        msg = f"mapeamento ambíguo para URI {uri!r}"
        raise ValueError(msg)
    prefixo, pasta = mais_especificos[0]
    resto = uri[len(prefixo) :]
    if not resto:
        return pasta
    return f"{pasta.rstrip('/')}/{resto.lstrip('/')}"


def mapear_tabelas(
    tabelas: Mapping[str, TableVersion],
    regras: Sequence[str],
) -> dict[str, TableVersion]:
    """Devolve cópia das tabelas com URIs remapeadas e ``delta_version`` preservada."""
    mapeamentos = analisar_mapeamentos(regras)
    if not mapeamentos:
        return dict(tabelas)
    return {
        table_id: TableVersion(
            table_id=tv.table_id,
            storage_uri=mapear_uri(tv.storage_uri, mapeamentos),
            delta_version=tv.delta_version,
            contract_version=tv.contract_version,
            quality_status=tv.quality_status,
        )
        for table_id, tv in tabelas.items()
    }


def _serializar_conferencia(conf: ConferenciaIndicador) -> dict[str, Any]:
    return {
        "classe": conf.classe,
        "niveis": {nivel: asdict(res) for nivel, res in conf.niveis.items()},
    }


def _serializar_resultado(res: ResultadoDetalhadoIndicador) -> dict[str, Any]:
    return {
        "conferencia": _serializar_conferencia(res.conferencia),
        "reconciliacao": {nivel: asdict(rec) for nivel, rec in res.reconciliacao.items()},
        "breakdowns_distintos": res.breakdowns_distintos,
    }


def _resumo_cobertura(
    resultados: Mapping[str, ResultadoDetalhadoIndicador],
) -> dict[str, Any]:
    por_classe: dict[str, int] = {}
    totais_comparadas = 0
    totais_iguais = 0
    totais_indisponiveis = 0
    totais_incompletas = 0
    for item in resultados.values():
        chave = item.conferencia.classe if item.conferencia.classe is not None else "null"
        por_classe[chave] = por_classe.get(chave, 0) + 1
        for nivel in item.conferencia.niveis.values():
            totais_comparadas += nivel.linhas_comparadas
            totais_iguais += nivel.linhas_iguais
            totais_indisponiveis += nivel.oficiais_indisponiveis_com_valor_municipal
            totais_incompletas += nivel.linhas_municipais_incompletas
    return {
        "indicadores_avaliados": len(resultados),
        "por_classe": dict(sorted(por_classe.items())),
        "linhas_comparadas": totais_comparadas,
        "linhas_iguais": totais_iguais,
        "oficiais_indisponiveis_com_valor_municipal": totais_indisponiveis,
        "linhas_municipais_incompletas": totais_incompletas,
    }


def executar_prova_adr_0067(
    tabelas: Mapping[str, TableVersion],
    indicadores_alvo: Sequence[str] | None = None,
    *,
    lote: int = LOTE_PADRAO,
) -> dict[str, Any]:
    """Separa a reprodução histórica dos dois recortes da regra conservadora."""
    alvo = (
        [ind for ind in indicadores_alvo if ind in RECORTES_ADR_0067]
        if indicadores_alvo is not None
        else list(RECORTES_ADR_0067)
    )
    if not alvo:
        return {}

    filtros = {ind: RECORTES_ADR_0067[ind] for ind in alvo}
    historicos = conferir_soma_municipios_diagnostico(
        tabelas,
        indicadores=alvo,
        filtro_breakdowns=filtros,
        exigir_completude=False,
        lote=lote,
    )
    conservadores_recorte = conferir_soma_municipios_diagnostico(
        tabelas,
        indicadores=alvo,
        filtro_breakdowns=filtros,
        exigir_completude=True,
        lote=lote,
    )
    conservadores_completo = conferir_soma_municipios_diagnostico(
        tabelas,
        indicadores=alvo,
        filtro_breakdowns=None,
        exigir_completude=True,
        lote=lote,
    )

    relatorio: dict[str, Any] = {}
    for ind in alvo:
        hist = historicos[ind]
        cons_rec = conservadores_recorte[ind]
        cons_full = conservadores_completo[ind]

        diferencas_niveis: dict[str, Any] = {}
        for nivel in NIVEIS_CONFERENCIA:
            h_rec = hist.reconciliacao.get(nivel)
            c_rec = cons_rec.reconciliacao.get(nivel)
            f_rec = cons_full.reconciliacao.get(nivel)
            if h_rec is None or c_rec is None or f_rec is None:
                continue
            diferencas_niveis[nivel] = {
                "linhas_removidas_por_incompletude": (
                    h_rec.linhas_comparadas - c_rec.linhas_comparadas
                ),
                "linhas_elegiveis_por_rounded_zero_recorte": c_rec.comparadas_com_rounded_zero,
                "oficiais_derived_sum_recorte": c_rec.oficiais_derived_sum,
                "oficiais_partial_sum_recorte": c_rec.oficiais_partial_sum,
                "oficiais_derived_ou_partial_incompletas_recorte": (
                    c_rec.oficiais_derived_ou_partial_incompletas
                ),
                "comparacoes_adicionais_no_indicador_completo": (
                    f_rec.linhas_comparadas - c_rec.linhas_comparadas
                ),
            }

        relatorio[ind] = {
            "classificacoes_recorte": list(filtros[ind]),
            "reproducao_historica_recorte": _serializar_resultado(hist),
            "conferencia_conservadora_recorte": _serializar_resultado(cons_rec),
            "conferencia_conservadora_indicador_completo": _serializar_resultado(cons_full),
            "reconciliacao": {
                "classe_historica": hist.conferencia.classe,
                "classe_conservadora_recorte": cons_rec.conferencia.classe,
                "classe_conservadora_indicador_completo": cons_full.conferencia.classe,
                "classe_permaneceu_igual": (
                    hist.conferencia.classe == cons_full.conferencia.classe
                ),
                "breakdowns_adicionais_no_indicador_completo": (
                    cons_full.breakdowns_distintos - cons_rec.breakdowns_distintos
                ),
                "por_nivel": diferencas_niveis,
            },
        }
    return relatorio


def _relator_progresso(inicio: float) -> Callable[[ProgressoIndicador], None]:
    """Imprime em stderr uma linha por indicador conferido, com tempo e pico de RSS."""

    def relatar(item: ProgressoIndicador) -> None:
        pico_mib = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
        print(
            f"[{item.posicao}/{item.total}] {item.indicator_id}: "
            f"{item.classe or 'sem comparação'}, {item.linhas_lidas} linhas, "
            f"{time.perf_counter() - inicio:.1f} s, pico {pico_mib:.0f} MiB",
            file=sys.stderr,
            flush=True,
        )

    return relatar


def _lote_positivo(texto: str) -> int:
    lote = int(texto)
    if lote < 1:
        msg = "deve ser maior que zero"
        raise argparse.ArgumentTypeError(msg)
    return lote


def _gravar_json_atomico(caminho: Path, payload: Mapping[str, Any]) -> None:
    caminho.parent.mkdir(parents=True, exist_ok=True)
    conteudo = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    fd, tmp_name = tempfile.mkstemp(dir=caminho.parent, prefix=f".{caminho.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(conteudo)
        Path(tmp_name).replace(caminho)
    except Exception:
        Path(tmp_name).unlink(missing_ok=True)
        raise


def _carregar_release_somente_leitura(release_id: str) -> dict[str, TableVersion]:
    settings = Settings()
    engine = create_engine(
        settings.postgres_url(),
        pool_size=1,
        max_overflow=0,
        pool_pre_ping=True,
        connect_args={
            "application_name": f"odb-{settings.env}-conferencia-municipios",
            "options": "-c default_transaction_read_only=on",
        },
    )
    try:
        servico = PublicationService(engine, _SemVerificador(), actor="conferencia_municipios")
        release = servico.get(release_id)
    finally:
        engine.dispose()
    return dict(release.tables)


def _construir_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--release",
        required=True,
        help="UUID completo do release publicado.",
    )
    parser.add_argument(
        "--indicador",
        dest="indicadores",
        action="append",
        default=None,
        help="Identificador de indicador a conferir (repetível).",
    )
    parser.add_argument(
        "--mapear",
        dest="mapeamentos",
        action="append",
        default=[],
        help="Regra PREFIXO=PASTA para remapear storage_uri preservando delta_version.",
    )
    parser.add_argument(
        "--lote",
        type=_lote_positivo,
        default=LOTE_PADRAO,
        metavar="N",
        help="Indicadores conferidos por vez (padrão: %(default)s); não altera o resultado.",
    )
    parser.add_argument(
        "--prova-adr-0067",
        action="store_true",
        help="Executa também a comparação histórica vs conservadora dos dois recortes.",
    )
    parser.add_argument(
        "--saida",
        type=Path,
        default=None,
        help="Caminho opcional para gravar o JSON completo de evidência.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Ponto de entrada da CLI somente leitura."""
    parser = _construir_parser()
    args = parser.parse_args(argv)

    try:
        release_id = str(uuid.UUID(args.release))
    except ValueError as exc:
        print(f"erro: --release deve ser um UUID completo válido: {exc}", file=sys.stderr)
        return 2

    inicio = time.perf_counter()
    tracemalloc.start()
    try:
        tabelas_release = _carregar_release_somente_leitura(release_id)
        tabelas = mapear_tabelas(tabelas_release, args.mapeamentos)
        resultados = conferir_soma_municipios_diagnostico(
            tabelas,
            indicadores=args.indicadores,
            lote=args.lote,
            progresso=_relator_progresso(inicio),
        )
        prova = (
            executar_prova_adr_0067(tabelas, args.indicadores, lote=args.lote)
            if args.prova_adr_0067
            else None
        )
    finally:
        _, pico_python = tracemalloc.get_traced_memory()
        tracemalloc.stop()

    duracao_s = round(time.perf_counter() - inicio, 3)
    rss_max_kib = int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)

    relatorio: dict[str, Any] = {
        "release_id": release_id,
        "somente_leitura": True,
        "metricas": {
            "duracao_segundos": duracao_s,
            "pico_memoria_python_bytes": pico_python,
            "pico_rss_kib": rss_max_kib,
            "cobertura": _resumo_cobertura(resultados),
        },
        "versoes_delta": {nome: tv.delta_version for nome, tv in sorted(tabelas.items())},
        "conferencia_municipios": {
            ind_id: _serializar_conferencia(item.conferencia) for ind_id, item in resultados.items()
        },
    }
    if prova is not None:
        relatorio["prova_adr_0067"] = prova

    if args.saida is not None:
        _gravar_json_atomico(args.saida, relatorio)

    resumo_stdout: dict[str, Any] = {
        "release_id": release_id,
        "metricas": relatorio["metricas"],
        "classes": {ind_id: item.conferencia.classe for ind_id, item in resultados.items()},
    }
    if args.saida is not None:
        resumo_stdout["saida"] = str(args.saida)
    print(json.dumps(resumo_stdout, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
