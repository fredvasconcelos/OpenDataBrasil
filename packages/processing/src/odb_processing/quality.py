"""Verificações de qualidade da Silver (§16).

Severidade:

* ``fail``: bloqueia a escrita da Silver (contrato, nulos obrigatórios,
  unicidade, domínio de códigos, erro de conversão);
* ``warn``: registrado, sem bloquear. Inclui divergências de reconciliação
  com os totais oficiais (decisão da Fase 3: a Silver reflete a fonte
  fielmente, e o uso na Gold é decidido depois) e códigos ausentes na
  referência territorial;
* ``pass``: verificação atendida.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum
from typing import Any, Literal

import polars as pl
import shapely

from odb_processing.contracts import Contract
from odb_processing.values import QUANTITATIVE, ValueStatus, plain


class CheckStatus(StrEnum):
    """Resultado de uma verificação."""

    PASS = "pass"  # noqa: S105 - não é senha
    WARN = "warn"
    FAIL = "fail"


@dataclass(frozen=True, slots=True)
class CheckResult:
    """Resultado de uma verificação de qualidade."""

    check_id: str
    status: CheckStatus
    message: str
    observed: Any = None
    expected: Any = None
    details: Mapping[str, Any] = field(default_factory=dict)


def blocking(results: Sequence[CheckResult]) -> list[CheckResult]:
    """Verificações que impedem a escrita."""
    return [r for r in results if r.status is CheckStatus.FAIL]


# ------------------------------------------------------------------------- genéricas


def check_contract(frame: pl.DataFrame, contract: Contract) -> CheckResult:
    """O lote segue exatamente o schema do contrato."""
    expected = contract.frame_schema()
    if frame.schema == expected:
        return CheckResult(
            "schema.contract", CheckStatus.PASS, f"{contract.name} {contract.version}"
        )
    diff = {
        c: {"observed": str(frame.schema.get(c)), "expected": str(expected.get(c))}
        for c in set(frame.schema) | set(expected)
        if frame.schema.get(c) != expected.get(c)
    }
    return CheckResult(
        "schema.contract", CheckStatus.FAIL, "schema difere do contrato", details=diff
    )


def check_required(frame: pl.DataFrame, contract: Contract) -> CheckResult:
    """Colunas obrigatórias sem nulos."""
    nulls = {c: n for c in contract.required if (n := frame[c].null_count())}
    if nulls:
        return CheckResult(
            "not_null.required", CheckStatus.FAIL, "nulos em colunas obrigatórias", observed=nulls
        )
    return CheckResult("not_null.required", CheckStatus.PASS, f"{len(contract.required)} colunas")


def check_unique(frame: pl.DataFrame, contract: Contract) -> CheckResult:
    """Chave de negócio única."""
    dup = frame.select(contract.key).is_duplicated().sum()
    if dup:
        sample = (
            frame.filter(frame.select(contract.key).is_duplicated()).head(5).select(contract.key)
        )
        return CheckResult(
            "unique.key",
            CheckStatus.FAIL,
            f"{dup} linhas com chave duplicada",
            observed=dup,
            details={"key": list(contract.key), "sample": sample.rows()},
        )
    return CheckResult(
        "unique.key", CheckStatus.PASS, f"chave {list(contract.key)}", observed=frame.height
    )


# ------------------------------------------------------------------------- SIDRA

# Domínio dos códigos territoriais por nível (estrutura de códigos do IBGE).
# Recortes especiais (docs/data_catalog/ibge-niveis-territoriais.md): 131 Amazônia
# Legal; 134 Amazônia Legal de UF (código da UF); 145 Território Quilombola por UF
# (UF + 3 dígitos do território); 1145 Território Quilombola; 125 Terra Indígena
# por UF (UF + 5 dígitos da terra); 1124 Coordenação Regional da Funai; 1125 Terra Indígena.
TERRITORY_PATTERNS = {
    "1": r"^1$",
    "2": r"^[1-5]$",
    "3": r"^[1-5]\d$",
    "6": r"^[1-5]\d{6}$",
    "131": r"^131$",
    "134": r"^[1-5]\d$",
    "145": r"^[1-5]\d{4}$",
    "1145": r"^\d{1,3}$",
    "125": r"^[1-5]\d{6}$",
    "1124": r"^19\d{3}$",
    "1125": r"^\d{1,5}$",
}
# Pares (filho → pai) reconciliáveis e como obter o código do pai a partir do filho.
RECONCILIATION_PAIRS: tuple[tuple[str, str, pl.Expr], ...] = (
    ("6", "1", pl.lit("1")),
    ("3", "1", pl.lit("1")),
    ("2", "1", pl.lit("1")),
    ("6", "3", pl.col("territory_id").str.slice(0, 2)),
    ("3", "2", pl.col("territory_id").str.slice(0, 1)),
    ("1145", "1", pl.lit("1")),
    ("145", "1145", pl.col("territory_id").str.slice(2).cast(pl.Int64).cast(pl.String)),
    ("145", "3", pl.col("territory_id").str.slice(0, 2)),
    ("134", "131", pl.lit("131")),
    ("1125", "1", pl.lit("1")),
    ("1124", "1", pl.lit("1")),
    ("125", "1125", pl.col("territory_id").str.slice(2).cast(pl.Int64).cast(pl.String)),
    ("125", "3", pl.col("territory_id").str.slice(0, 2)),
)


def check_territory_domain(frame: pl.DataFrame) -> CheckResult:
    """Códigos territoriais coerentes com o nível."""
    bad: dict[str, int] = {}
    for level, pattern in TERRITORY_PATTERNS.items():
        rows = frame.filter(pl.col("territorial_level") == level)
        if rows.height and (n := rows.filter(~pl.col("territory_id").str.contains(pattern)).height):
            bad[level] = n
    if bad:
        return CheckResult(
            "domain.territory_id", CheckStatus.FAIL, "códigos fora do padrão do nível", observed=bad
        )
    return CheckResult("domain.territory_id", CheckStatus.PASS, "códigos coerentes com o nível")


def check_value_status(frame: pl.DataFrame) -> list[CheckResult]:
    """Distribuição dos estados de valor; erro de conversão bloqueia."""
    dist = dict(frame.group_by("value_status").len().sort("value_status").iter_rows())
    results = [
        CheckResult("values.status_distribution", CheckStatus.PASS, "distribuição", observed=dist)
    ]
    errors = dist.get(ValueStatus.CONVERSION_ERROR.value, 0)
    if errors:
        sample = frame.filter(pl.col("value_status") == ValueStatus.CONVERSION_ERROR.value)
        results.append(
            CheckResult(
                "values.conversion_error",
                CheckStatus.FAIL,
                f"{errors} valores não reconhecidos",
                observed=errors,
                details={"sample": sample["value_raw"].unique().head(10).to_list()},
            )
        )
    else:
        results.append(
            CheckResult("values.conversion_error", CheckStatus.PASS, "nenhum valor não reconhecido")
        )
    return results


def check_reconciliation(
    frame: pl.DataFrame, additive: Mapping[str, Literal["exact", "rounding"]]
) -> list[CheckResult]:
    """Soma dos territórios filhos contra o valor oficial publicado para o pai.

    * só entram valores quantitativos (``valid``, ``rounded_zero``,
      ``true_zero``). Ausências não são tratadas como zero;
    * ``exact``: a diferença precisa ser 0;
    * ``rounding``: tolera ``0,5 * 10**-d * (n_filhos + 1)``, em que ``d`` é o
      maior número de casas publicadas;
    * grupos com filhos sem valor quantitativo (por exemplo, ``X``, suprimido
      para não identificar o informante) são **incompletos**: a soma conhecida
      só pode ficar abaixo do total oficial. Passar dele é divergência; ficar
      abaixo é esperado e vai para os detalhes, sem aviso.
    """
    results: list[CheckResult] = []
    quantitative = [s.value for s in QUANTITATIVE]
    usable = frame.filter(pl.col("value_status").is_in(quantitative))
    present = set(frame["territorial_level"].unique().to_list())
    for variable, mode in sorted(additive.items()):
        rows = usable.filter(pl.col("variable_id") == variable)
        if rows.is_empty():
            results.append(
                CheckResult(f"reconciliation.{variable}", CheckStatus.WARN, "variável sem valores")
            )
            continue
        for child, parent, parent_code in RECONCILIATION_PAIRS:
            if not {child, parent} <= present:
                continue
            check_id = f"reconciliation.{variable}.n{child}_n{parent}"
            is_quant = pl.col("value_status").is_in(quantitative)
            sums = (
                frame.filter(
                    (pl.col("variable_id") == variable) & (pl.col("territorial_level") == child)
                )
                .with_columns(parent_code.alias("parent_id"))
                .group_by("period", "classification_key", "parent_id")
                .agg(
                    pl.col("value").filter(is_quant).sum().alias("children_sum"),
                    is_quant.sum().alias("children"),
                    (~is_quant).sum().alias("missing"),
                    pl.col("value_decimals").max().alias("decimals"),
                )
                .filter(pl.col("children") > 0)
            )
            parents = rows.filter(pl.col("territorial_level") == parent).select(
                "period",
                "classification_key",
                pl.col("territory_id").alias("parent_id"),
                pl.col("value").alias("official"),
                pl.col("value_decimals").alias("parent_decimals"),
            )
            joined = parents.join(
                sums, on=["period", "classification_key", "parent_id"], how="inner"
            )
            divergent: list[dict[str, Any]] = []
            incomplete = 0
            for r in joined.iter_rows(named=True):
                diff: Decimal = r["children_sum"] - r["official"]
                decimals = max(r["decimals"] or 0, r["parent_decimals"] or 0)
                tolerance = (
                    Decimal(0)
                    if mode == "exact"
                    else Decimal("0.5") * Decimal(10) ** -decimals * (r["children"] + 1)
                )
                if r["missing"] and diff <= tolerance:
                    incomplete += 1
                    continue
                if abs(diff) > tolerance:
                    divergent.append(
                        {
                            "period": r["period"],
                            "classification_key": r["classification_key"],
                            "parent_id": r["parent_id"],
                            "official": plain(r["official"]),
                            "children_sum": plain(r["children_sum"]),
                            "difference": plain(diff),
                            "children": r["children"],
                            "children_without_value": r["missing"],
                        }
                    )
            compared = joined.height
            if divergent:
                periods = sorted({d["period"] for d in divergent})
                results.append(
                    CheckResult(
                        check_id,
                        CheckStatus.WARN,
                        f"{len(divergent)} de {compared} totais divergem do valor oficial "
                        f"(períodos {periods})",
                        observed=len(divergent),
                        expected=0,
                        details={
                            "mode": mode,
                            "incomplete": incomplete,
                            "divergent": divergent[:200],
                        },
                    )
                )
            else:
                suffix = (
                    f"; {incomplete} incompletos por valores sem número (soma abaixo do oficial)"
                    if incomplete
                    else ""
                )
                results.append(
                    CheckResult(
                        check_id,
                        CheckStatus.PASS,
                        f"{compared} totais conferem ({mode}){suffix}",
                        observed=compared,
                        details={"incomplete": incomplete},
                    )
                )
    return results


def check_territorial_reference(
    frame: pl.DataFrame, reference_ids: set[str] | None, reference_label: str
) -> CheckResult:
    """Municípios com valor quantitativo existem na referência territorial (DTB)."""
    check_id = "reference.municipality"
    if reference_ids is None:
        return CheckResult(check_id, CheckStatus.WARN, f"referência {reference_label} indisponível")
    municipalities = frame.filter(
        (pl.col("territorial_level") == "6")
        & (pl.col("value_status") != ValueStatus.NOT_AVAILABLE.value)
    )["territory_id"].unique()
    if municipalities.is_empty():
        return CheckResult(check_id, CheckStatus.PASS, "sem nível municipal")
    missing = sorted(set(municipalities.to_list()) - reference_ids)
    if missing:
        return CheckResult(
            check_id,
            CheckStatus.WARN,
            f"{len(missing)} municípios ausentes em {reference_label}",
            observed=len(missing),
            details={"missing": missing[:200]},
        )
    return CheckResult(
        check_id,
        CheckStatus.PASS,
        f"{municipalities.len()} municípios presentes em {reference_label}",
        observed=municipalities.len(),
    )


def sidra_checks(
    frame: pl.DataFrame,
    contract: Contract,
    additive: Mapping[str, Literal["exact", "rounding"]],
    reference_ids: set[str] | None,
    reference_label: str,
) -> list[CheckResult]:
    """Conjunto de verificações de uma tabela SIDRA."""
    contract_check = check_contract(frame, contract)
    if contract_check.status is CheckStatus.FAIL:
        return [contract_check]
    return [
        contract_check,
        check_required(frame, contract),
        check_unique(frame, contract),
        check_territory_domain(frame),
        *check_value_status(frame),
        *check_reconciliation(frame, additive),
        check_territorial_reference(frame, reference_ids, reference_label),
    ]


# ------------------------------------------------------------------------- DTB


def dtb_checks(frame: pl.DataFrame, contract: Contract) -> list[CheckResult]:
    """Verificações da DTB de municípios."""
    contract_check = check_contract(frame, contract)
    if contract_check.status is CheckStatus.FAIL:
        return [contract_check]
    results = [contract_check, check_required(frame, contract), check_unique(frame, contract)]
    inconsistent = frame.filter(
        ~pl.col("municipality_id").str.contains(r"^[1-5]\d{6}$")
        | (pl.col("municipality_id") != pl.col("uf_id") + pl.col("municipality_local_code"))
        | pl.col("region_name").is_null()
    ).height
    results.append(
        CheckResult(
            "domain.municipality_id",
            CheckStatus.FAIL if inconsistent else CheckStatus.PASS,
            f"{inconsistent} códigos inconsistentes (UF + código local)",
            observed=inconsistent,
            expected=0,
        )
    )
    ufs = frame["uf_id"].n_unique()
    results.append(
        CheckResult(
            "coverage.uf",
            CheckStatus.PASS if ufs == 27 else CheckStatus.WARN,  # noqa: PLR2004 - 26 UFs + DF
            f"{ufs} unidades da federação",
            observed=ufs,
            expected=27,
        )
    )
    return results


def mesh_checks(
    frame: pl.DataFrame,
    contract: Contract,
    *,
    expected_count: int | None,
    reference_ids: set[str] | None,
    reference_label: str,
) -> list[CheckResult]:
    """Verificações de uma malha territorial.

    ``fail``: contrato, obrigatórios, chave única, geometria inválida ou vazia.
    ``warn``: contagem diferente da esperada e códigos fora da referência
    territorial (por exemplo, as lagoas da malha municipal) ou ausentes dela.
    """
    contract_check = check_contract(frame, contract)
    if contract_check.status is CheckStatus.FAIL:
        return [contract_check]
    results = [contract_check, check_required(frame, contract), check_unique(frame, contract)]
    geoms = shapely.from_wkb(frame["geometry_wkb"].to_list())
    invalid = [
        code
        for code, geom in zip(frame["code"].to_list(), geoms, strict=True)
        if geom is None or geom.is_empty or not geom.is_valid
    ]
    results.append(
        CheckResult(
            "geometry.valid",
            CheckStatus.FAIL if invalid else CheckStatus.PASS,
            f"{len(invalid)} geometrias inválidas ou vazias",
            observed=len(invalid),
            expected=0,
            details={"codes": invalid[:50]} if invalid else {},
        )
    )
    if expected_count is not None:
        results.append(
            CheckResult(
                "coverage.count",
                CheckStatus.PASS if frame.height == expected_count else CheckStatus.WARN,
                f"{frame.height} polígonos (esperados {expected_count})",
                observed=frame.height,
                expected=expected_count,
            )
        )
    if reference_ids is not None:
        codes = set(frame["code"].to_list())
        extra = sorted(codes - reference_ids)
        missing = sorted(reference_ids - codes)
        names = dict(zip(frame["code"].to_list(), frame["name"].to_list(), strict=True))
        results.append(
            CheckResult(
                "reference.territory",
                CheckStatus.WARN if extra or missing else CheckStatus.PASS,
                f"{len(extra)} polígonos fora de {reference_label}; "
                f"{len(missing)} territórios da referência sem polígono",
                observed=len(extra) + len(missing),
                expected=0,
                details={
                    "not_in_reference": [{"code": c, "name": names[c]} for c in extra[:50]],
                    "without_geometry": missing[:50],
                },
            )
        )
    return results


def sim_checks(
    counts: Mapping[str, Mapping[str, int | None]],
    other_uf: Mapping[str, Mapping[str, int]],
) -> list[CheckResult]:
    """Avisos do SIM (ADR-0011), que não bloqueiam a escrita.

    ``counts``: ano → ``{"states": registros nas UFs, "national": registros no DOBR}``. O
    DOBR não entra na Silver; uma diferença aponta um arquivo revisado de um lado só.
    ``other_uf``: arquivo → {UF de residência: registros}. Esses óbitos contam na UF de
    residência (código do município), não na UF do arquivo. Sem o DOBR, ou com contagem
    diferente, o ano fica sem o nível Brasil.
    """
    both = {
        y: c
        for y, c in counts.items()
        if c.get("national") is not None and c.get("states") is not None
    }
    differ = {y: dict(c) for y, c in both.items() if c["national"] != c["states"]}
    missing = sorted(set(counts) - set(both))
    moved = sum(sum(v.values()) for v in other_uf.values())
    return [
        CheckResult(
            "sim.national_file",
            CheckStatus.WARN if differ or missing else CheckStatus.PASS,
            f"{len(both)} anos conferidos com o arquivo nacional DOBR"
            + (
                f"; {len(differ)} com contagem diferente (sem nível Brasil)"
                if differ
                else "; contagens iguais"
            )
            + (f"; anos sem um dos lados (sem nível Brasil): {missing}" if missing else ""),
            observed=len(differ),
            expected=0,
            details={"differ": differ, "missing": missing},
        ),
        CheckResult(
            "sim.other_uf_residents",
            CheckStatus.WARN if other_uf else CheckStatus.PASS,
            (
                f"{moved} óbitos em {len(other_uf)} arquivos com residência em outra UF: "
                "contados na UF de residência (código do município)"
                if other_uf
                else "todos os registros residem na UF do arquivo"
            ),
            observed=moved,
            expected=0,
            details={"files": {k: dict(v) for k, v in other_uf.items()}},
        ),
    ]


def sinesp_checks(report: Any) -> list[CheckResult]:
    """Avisos da conversão do SINESP VDE (ADR-0012): não bloqueiam a escrita.

    ``report`` é o ``VdeReport`` de ``odb_processing.sinesp`` (tipado como ``Any`` para
    não criar dependência circular entre os módulos).
    """
    unmatched = dict(report.unmatched)
    lines = sum(unmatched.values())
    canonical = (
        [
            CheckResult(
                "sinesp.canonical_source",
                CheckStatus.PASS,
                "Linhas originais preservadas; pesos normalizados em 13 casas (ADR-0059)",
                observed=report.canonical_source.get("rows"),
                details=report.canonical_source,
            )
        ]
        if report.canonical_source
        else []
    )
    return [
        *canonical,
        CheckResult(
            "sinesp.municipality_names",
            CheckStatus.WARN if unmatched else CheckStatus.PASS,
            (
                f"{len(unmatched)} nomes de município sem correspondência na DTB "
                f"({lines} linhas, contadas só na UF)"
                if unmatched
                else "todos os municípios casam com a DTB"
            ),
            observed=len(unmatched),
            expected=0,
            details={"unmatched": dict(list(unmatched.items())[:200])},
        ),
        CheckResult(
            "sinesp.duplicated_keys",
            CheckStatus.WARN if report.duplicated_keys else CheckStatus.PASS,
            (
                f"{report.duplicated_keys} chaves com mais de uma linha (somadas, "
                "conforme a nota da página de download)"
            ),
            observed=report.duplicated_keys,
            expected=0,
        ),
        CheckResult(
            "sinesp.federal_empty",
            CheckStatus.PASS,
            (
                f"{len(report.federal_empty)} eventos com série federal (PF/PRF) vazia no ano "
                "em alguma UF: tratada como não se aplica, fora da soma"
            ),
            observed=len(report.federal_empty),
            details={"federal_empty": dict(report.federal_empty)},
        ),
        CheckResult(
            "sinesp.coverage",
            CheckStatus.WARN if report.coverage_unknown_events else CheckStatus.PASS,
            (
                f"tabela de cobertura: {sum(report.coverage_applied.values())} linhas estaduais "
                f"marcadas indisponíveis em {len(report.coverage_applied)} entradas"
                + (
                    f"; eventos ausentes na planilha: {report.coverage_unknown_events}"
                    if report.coverage_unknown_events
                    else ""
                )
            ),
            observed=sum(report.coverage_applied.values()),
            details={
                "applied": dict(report.coverage_applied),
                "unknown_events": list(report.coverage_unknown_events),
            },
        ),
        CheckResult(
            "sinesp.events",
            CheckStatus.PASS,
            f"{len(report.events)} eventos e a medida usada em cada um",
            observed=len(report.events),
            details={"events": dict(report.events)},
        ),
    ]


# ------------------------------------------------------------------ contas públicas


def contas_checks(
    frame: pl.DataFrame,
    contract: Contract,
    *,
    records: int,
    value_columns: Sequence[str] = (),
    period: str | None = None,
    period_expr: pl.Expr | None = None,
    source_columns: Sequence[str] = (),
    max_unresolved_territory: int = 0,
) -> list[CheckResult]:
    """Verificações da Silver das contas públicas (ADR-0030 a 0035), lote a lote.

    Bloqueiam (``fail``): contrato, nulos obrigatórios, chave, registros lidos diferentes
    dos contados na fonte, valor fora do formato, período diferente do arquivo e município
    não resolvido acima de ``max_unresolved_territory`` linhas no lote. Até esse teto, o
    caso é ``warn`` e a linha fica na UF, sem município, nunca atribuída por semelhança de
    nome (caso real: "CACHOEIRA DO PAJEU"/MG, SIAFI 4196, fora da TABMUN, 2025-03/04).
    Informam (``pass``/``warn``): linhas idênticas preservadas, classe do favorecido não
    determinada e a soma de cada valor (insumo da reconciliação da Gold).
    """
    contract_check = check_contract(frame, contract)
    if contract_check.status is CheckStatus.FAIL:
        return [contract_check]
    results = [contract_check, check_required(frame, contract), check_unique(frame, contract)]
    results.append(
        CheckResult(
            "rows.source_records",
            CheckStatus.PASS if frame.height == records else CheckStatus.FAIL,
            f"{frame.height} linhas lidas, {records} registros na fonte",
            observed=frame.height,
            expected=records,
        )
    )
    for column in value_columns:
        raw = f"{column}_raw"
        bad = frame.filter(pl.col(raw).is_not_null() & pl.col(column).is_null())
        totals = frame.select(pl.col(column).sum()).item()
        results.append(
            CheckResult(
                f"value.format.{column}",
                CheckStatus.FAIL if bad.height else CheckStatus.PASS,
                f"{bad.height} valores fora do formato; soma {totals}",
                observed=bad.height,
                expected=0,
                details={"sum": plain(totals), "sample": bad[raw].head(5).to_list()},
            )
        )
    if period is not None and period_expr is not None:
        wrong = frame.filter(period_expr != period)
        results.append(
            CheckResult(
                "period.matches_file",
                CheckStatus.FAIL if wrong.height else CheckStatus.PASS,
                f"{wrong.height} linhas com período diferente de {period}",
                observed=wrong.height,
                expected=0,
            )
        )
    if "territory_status" in frame.columns:
        unresolved = frame.filter(pl.col("territory_status") == "nao_resolvido")
        sample = (
            unresolved.select("uf", "municipality_name_source").unique().head(10).rows()
            if unresolved.height
            else []
        )
        if not unresolved.height:
            status = CheckStatus.PASS
        elif unresolved.height <= max_unresolved_territory:
            status = CheckStatus.WARN
        else:
            status = CheckStatus.FAIL
        results.append(
            CheckResult(
                "territory.resolved",
                status,
                f"{unresolved.height} linhas sem município IBGE",
                observed=unresolved.height,
                expected=0,
                details={
                    "max_unresolved_territory": max_unresolved_territory,
                    "sample": sample,
                    "status": dict(frame["territory_status"].value_counts().rows()),
                    "method": {
                        str(k): v for k, v in frame["territory_method"].value_counts().rows()
                    },
                },
            )
        )
    if "recipient_class" in frame.columns:
        unclassified = frame.filter(pl.col("recipient_class") == "nao_classificado").height
        results.append(
            CheckResult(
                "recipient_class.classified",
                CheckStatus.WARN if unclassified else CheckStatus.PASS,
                f"{unclassified} linhas sem classe de favorecido",
                observed=unclassified,
                details={"classes": dict(frame["recipient_class"].value_counts().rows())},
            )
        )
    if source_columns:
        # Cópias além da primeira: duas linhas iguais contam 1.
        identical = frame.height - frame.select(source_columns).unique().height
        results.append(
            CheckResult(
                "rows.identical_preserved",
                CheckStatus.PASS,
                f"{identical} repetições de linhas idênticas na fonte, preservadas (§9.2)",
                observed=identical,
            )
        )
    return results
