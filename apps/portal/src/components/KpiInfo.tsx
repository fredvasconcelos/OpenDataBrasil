"use client";

import { useTranslations } from "next-intl";

import { useRef } from "react";

import { allSourceTables, tablesInUse } from "@/lib/source-tables";
import type { Kpi } from "@/lib/types";
import { useMediaQuery, WIDE_QUERY } from "@/lib/useMediaQuery";
import { formatPeriod } from "@/lib/format";
import { CopyCitation } from "@/components/CopyCitation";
import { License } from "@/components/License";
import { RULE_VERSION, unitDisplay } from "@/lib/displayUnits";
import { accessDate, sourceTableText } from "@/lib/summary";

// Metadados visíveis do indicador (§19.4). Design System ODBr:
// - a linha da fonte (fonte, tabela, link oficial, licença, release) fica sempre visível;
// - descrição, unidade, períodos, método e limitações ficam em "Sobre este indicador".
// - "Método" (DS 2.3.10): como os valores derivados são calculados (correção por índice de
//   preços, agregação no tempo); a correção em uso aparece primeiro.
// - Tabelas de origem (DS 2.9): com um detalhe de tabela-irmã ativo, a linha da fonte cita
//   as tabelas em uso, cada uma com o link oficial ("4487 (Total) e 4490 (Cor ou raça)");
//   sem detalhe, a principal e um botão "N tabelas de origem", que abre a lista completa.
// Na tela cheia (≥ 1600 px) o bloco vira o rodapé do painel e começa fechado;
// nas telas menores começa aberto, como cartão no fim da página.
export function KpiInfo({
  kpi,
  releaseId,
  correction = null,
  dimensions = [],
}: {
  kpi: Kpi;
  releaseId: string;
  correction?: string | null;
  /** Detalhes ativos em "Detalhar por": escolhem as tabelas citadas na linha da fonte. */
  dimensions?: string[];
}) {
  const t = useTranslations("meta");
  const tc = useTranslations("citation");
  // ADR-0047: escala de exibição da unidade (D7, nota junto da fonte; D8.1, seção da ficha).
  const display = kpi.value_encoding ? null : unitDisplay(kpi.unit);
  const more = useRef<HTMLDetailsElement>(null);
  const inUse = tablesInUse(kpi, dimensions, t("tableTotal"));
  const all = allSourceTables(kpi, t("tableTotal"));
  const sidra = kpi.source.system === "SIDRA" || !kpi.source.institution;
  const openTables = () => {
    if (more.current) more.current.open = true;
    document.getElementById("tabelas-origem")?.scrollIntoView({ block: "nearest" });
  };
  const span = (periods: string[]) =>
    periods.length > 3
      ? `${formatPeriod(periods[0] ?? "")}–${formatPeriod(periods.at(-1) ?? "")}`
      : periods.map((p) => formatPeriod(p)).join(", ");
  const tg = useTranslations("grainNotes");
  const corrections = [...(kpi.corrections ?? [])].sort(
    (a, b) => Number(b.correction_id === correction) - Number(a.correction_id === correction),
  );
  const hasMethod = corrections.length > 0 || Boolean(kpi.time_aggregation);
  const wide = useMediaQuery(WIDE_QUERY);
  const periods =
    kpi.periods.length > 1
      ? `${formatPeriod(kpi.periods[0] ?? "")}–${formatPeriod(kpi.periods.at(-1) ?? "")} (${kpi.periods.length})`
      : formatPeriod(kpi.periods[0] ?? "");
  return (
    <section className="card meta" aria-labelledby="meta-title">
      <h2 id="meta-title" className="sr-only">
        {t("title")}
      </h2>
      {/* Selo de proveniência (canvas do painel, proposta 3): fonte, licença e versão dos
          dados como itens rotulados, com "Copiar citação" ao lado. */}
      <div className="meta-source meta-seal">
        <div className="seal-item seal-source">
          <span className="seal-label">{t("source")}</span>
          <span className="seal-value">
            {kpi.source.institution ?? "IBGE"} ·{" "}
            {inUse.length > 1 ? (
              <>
                {/* Detalhe de tabela-irmã ativo: as tabelas em uso, cada uma com o link oficial. */}
                {sidra ? t("tablesSidra") : t("tablesOther")}{" "}
                {inUse.map((tb, i) => (
                  <span key={tb.id}>
                    {i > 0 ? (i === inUse.length - 1 ? ` ${t("and")} ` : ", ") : null}
                    {tb.url ? (
                      <a href={tb.url} target="_blank" rel="noreferrer" title={t("officialTable", { table: tb.id })}>
                        {tb.id}
                      </a>
                    ) : (
                      tb.id
                    )}{" "}
                    ({tb.role.join(", ")})
                  </span>
                ))}
                , {t("variable", { variable: kpi.source.source_variable_id })}
              </>
            ) : (
              <>
                {/* SIDRA: "Tabela SIDRA N"; outras fontes (ex.: Sinesp VDE): o identificador da tabela. */}
                {t(sidra ? "table" : "tableOther", {
                  table: kpi.source.source_table_id,
                  variable: kpi.source.source_variable_id,
                })}
                {kpi.source.reference_url ? (
                  <>
                    {" · "}
                    <a href={kpi.source.reference_url} target="_blank" rel="noreferrer">
                      {t("official")}
                    </a>
                  </>
                ) : null}
                {all.length > 1 ? (
                  <>
                    {" · "}
                    <button type="button" className="link-btn" aria-controls="tabelas-origem" onClick={openTables}>
                      {t("moreTables", { count: all.length })}
                    </button>
                  </>
                ) : null}
              </>
            )}
          </span>
        </div>
        <div className="seal-item">
          <span className="seal-label">{t("license")}</span>
          <span className="seal-value"><License id={kpi.source.license_id} /></span>
        </div>
        <div className="seal-item">
          <span className="seal-label">{t("release")}</span>
          <span className="seal-value"><code>{releaseId.slice(0, 8)}</code></span>
        </div>
        <CopyCitation
          indicator
          build={(url) =>
            tc("text", {
              institution: kpi.source.institution ?? "IBGE",
              label: kpi.label,
              table: sourceTableText(kpi.source),
              release: releaseId.slice(0, 8),
              date: accessDate(),
              url,
            })
          }
        />
      </div>
      {display && display.factor !== 1 ? (
        <p className="meta-source small muted">{t("display.note", { unit: kpi.unit.toLowerCase() })}</p>
      ) : null}
      <details ref={more} key={wide ? "wide" : "narrow"} className="meta-more" open={!wide}>
        <summary>
          {t("title")}
          {hasMethod ? ` · ${t("method")}` : ""}
          {kpi.caveats.length ? ` · ${t("caveats")} (${kpi.caveats.length})` : ""}
        </summary>
        <div className="meta-body">
        <p>{kpi.description}</p>
        <dl>
          <dt>{t("unit")}</dt>
          <dd>{kpi.unit}</dd>
          <dt>{t("periods")}</dt>
          <dd>{periods}</dd>
          <dt>{t("release")}</dt>
          <dd>
            <code>{releaseId}</code>
          </dd>
        </dl>
        <h3>{t("display.title")}</h3>
        <p className="small">
          {kpi.value_encoding
            ? t("display.nominal")
            : display
            ? t("display.abbreviated", {
                unit: kpi.unit.toLowerCase(),
                factor: display.factor.toLocaleString("pt-BR"),
                base: display.plural,
                rule: RULE_VERSION,
              })
            : t("display.asPublished", { rule: RULE_VERSION })}
        </p>
        {hasMethod ? (
          <>
            <h3 id="metodo">{t("method")}</h3>
            <ul className="small method-list">
              {corrections.map((c) => (
                <li key={c.correction_id}>
                  <strong>
                    {t("correctedBy", { label: c.label })}
                    {c.correction_id === correction ? ` ${t("inUse")}` : ""}:
                  </strong>{" "}
                  {c.note}
                </li>
              ))}
              {kpi.time_aggregation ? (
                <li>
                  <strong>{t("timeAggregation")}:</strong> {tg(kpi.time_aggregation)}
                </li>
              ) : null}
            </ul>
          </>
        ) : null}
        {kpi.phases?.length ? (
          <>
            <h3 id="mudancas-serie" tabIndex={-1}>
              {t("phasesTitle")}
            </h3>
            <p className="small">{t("phasesLead")}</p>
            <ul className="small source-tables">
              {kpi.phases.map((f) => {
                const url = all.find((tb) => tb.id === f.table_id)?.url;
                const text = t(f.first_period === f.last_period ? "phaseItemSingle" : "phaseItem", {
                  first: f.first_period,
                  last: f.last_period,
                  table: f.table_id,
                  regime: f.regime,
                });
                return (
                  <li key={f.table_id}>
                    {url ? (
                      <a href={url} target="_blank" rel="noreferrer">
                        {text}
                      </a>
                    ) : (
                      text
                    )}
                    {f.change_note ? <div className="muted">{f.change_note}</div> : null}
                  </li>
                );
              })}
            </ul>
          </>
        ) : all.length > 1 ? (
          <>
            <h3 id="tabelas-origem" tabIndex={-1}>
              {t("sourceTables")}
            </h3>
            <p className="small">{t("sourceTablesLead")}</p>
            <ul className="small source-tables">
              {all.map((tb) => (
                <li key={tb.id}>
                  <strong>
                    {tb.url ? (
                      <a href={tb.url} target="_blank" rel="noreferrer">
                        {sidra ? t("tableSidraShort", { table: tb.id }) : tb.id}
                      </a>
                    ) : sidra ? (
                      t("tableSidraShort", { table: tb.id })
                    ) : (
                      tb.id
                    )}
                  </strong>
                  {tb.role.length ? ` · ${tb.role.join(", ")}` : null}
                  {tb.periods.length ? ` · ${span(tb.periods)}` : null}
                </li>
              ))}
            </ul>
          </>
        ) : null}
        {kpi.caveats.length ? (
          <>
            <h3>{t("caveats")}</h3>
            <ul className="small">
              {kpi.caveats.map((c) => (
                <li key={c}>{c}</li>
              ))}
            </ul>
          </>
        ) : null}
        </div>
      </details>
    </section>
  );
}
