import { getFormatter, getTranslations } from "next-intl/server";

import { getPlans } from "@/lib/admin/api";

import { adminScreen, type Query } from "../AdminScreen";

export const dynamic = "force-dynamic";

const COLUMNS = ["name", "description", "perMinute", "burst", "perDay", "rowsPerDay"] as const;

// Só leitura: planos e teto global são definidos fora do portal.
export default async function AdminPlansPage({ searchParams }: { searchParams: Promise<Query> }) {
  const t = await getTranslations("admin");
  const format = await getFormatter();
  return adminScreen({
    path: "/admin/planos",
    section: "plans",
    title: t("plans.title"),
    query: await searchParams,
    load: getPlans,
    render: ({ plans, global }) => (
      <>
        <section aria-labelledby="admin-planos">
          <h2 id="admin-planos">{t("plans.perAccount")}</h2>
          <div className="table-wrap" tabIndex={0} role="region" aria-label={t("plans.tableRegion")}>
            <table className="data-table admin-table" aria-labelledby="admin-planos">
              <thead>
                <tr>
                  {COLUMNS.map((column) => (
                    <th key={column} scope="col">
                      {t(`plans.columns.${column}`)}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {plans.map((plan) => (
                  <tr key={plan.name}>
                    <th scope="row">{plan.name}</th>
                    <td className="admin-wrap">{plan.description}</td>
                    <td>{format.number(plan.requests_per_minute)}</td>
                    <td>{format.number(plan.burst)}</td>
                    <td>{format.number(plan.requests_per_day)}</td>
                    <td>{format.number(plan.rows_per_day)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
        <section aria-labelledby="admin-teto">
          <h2 id="admin-teto">{t("plans.global")}</h2>
          <dl className="conta-facts">
            <div>
              <dt>{t("plans.columns.perMinute")}</dt>
              <dd>{format.number(global.requests_per_minute)}</dd>
            </div>
            <div>
              <dt>{t("plans.columns.perDay")}</dt>
              <dd>{format.number(global.requests_per_day)}</dd>
            </div>
            <div>
              <dt>{t("plans.expensive")}</dt>
              <dd>{format.number(global.expensive_concurrent)}</dd>
            </div>
          </dl>
        </section>
      </>
    ),
  });
}
