import { useTranslations } from "next-intl";

import { contasQuery } from "@/lib/api/contas";
import { brl, periodLabel, periodsLabel } from "@/lib/contas/format";
import type { ContasTable } from "@/lib/contas/types";

/** Composição e links do mesmo recorte do montante exibido. */
export function ContasSourceDetails({ table, territory, area }: { table: ContasTable; territory: string; area: string | null }) {
  const t = useTranslations("contas.sources");
  const sources = table.provenance.source_components ?? [];
  const query = contasQuery({ lens: "A", geography_key: table.geography_key, periods: table.provenance.periods, group_by: "value_source", filter: table.filters });
  return <div className="contas-source">
    <h3>{t("title")}</h3>
    <p>{territory} · {periodsLabel(table.provenance.periods)} · {area ?? t("allAreas")}</p>
    {sources.length ? <div className="table-wrap"><table className="data-table contas-source-table">
      <caption className="sr-only">{t("title")}</caption>
      <thead><tr><th scope="col">{t("source")}</th><th scope="col">{t("value")}</th></tr></thead>
      <tbody>{sources.map((source) => <tr key={source.source_id}><th scope="row">{source.label}</th><td>{brl(source.value)}</td></tr>)}</tbody>
      <tfoot><tr><th scope="row">{t("total")}</th><td>{brl(table.value_total)}</td></tr></tfoot>
    </table></div> : <p>{t("unavailable")}</p>}
    <p>{t("explanation")}</p>
    <details className="contas-source-check"><summary>{t("consult")}</summary><div className="meta-body">
      <p>{t("scope")}</p>
      {sources.map((source) => <div key={source.source_id}>
        <h4>{source.label}</h4><p>{t("componentMonths")}: {source.periods.map(periodLabel).join(", ")}</p><p>{source.instructions}</p>
        <ul>
          {source.reference_url ? <li><a href={source.reference_url} target="_blank" rel="noopener noreferrer">{t("official")}<span className="sr-only"> {t("newTab")}</span></a></li> : null}
          {source.download_url ? <li><a href={source.download_url} target="_blank" rel="noopener noreferrer">{t("download")}<span className="sr-only"> {t("newTab")}</span></a></li> : null}
        </ul>
        <p>{source.license}</p>
      </div>)}
      <p><a href={`/odb-api/contas/table${query}`} target="_blank" rel="noopener noreferrer">{t("api")}<span className="sr-only"> {t("newTab")}</span></a></p>
      <p>{t("apiNote")}</p>
      {table.notes.map((note) => <p key={note}>{note}</p>)}
    </div></details>
  </div>;
}
