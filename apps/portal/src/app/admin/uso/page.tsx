import { getFormatter, getTranslations } from "next-intl/server";

import { listAccounts, listUsage, type UsageDay } from "@/lib/admin/api";

import { adminScreen, type Query } from "../AdminScreen";

export const dynamic = "force-dynamic";

/** Totais por conta, da que mais pediu para a que menos pediu. */
function byAccount(usage: UsageDay[]) {
  const totals = new Map<string, { email: string; days: number; requests: number; rows: number }>();
  for (const u of usage) {
    const total = totals.get(u.email) ?? { email: u.email, days: 0, requests: 0, rows: 0 };
    total.days += 1;
    total.requests += u.requests;
    total.rows += u.rows;
    totals.set(u.email, total);
  }
  return [...totals.values()].sort((a, b) => b.requests - a.requests || a.email.localeCompare(b.email));
}

export default async function AdminUsagePage({ searchParams }: { searchParams: Promise<Query> }) {
  const t = await getTranslations("admin");
  const format = await getFormatter();
  return adminScreen({
    path: "/admin/uso",
    section: "usage",
    title: t("usage.title"),
    query: await searchParams,
    load: async (config, token) => {
      const [usage, accounts] = await Promise.all([listUsage(config, token), listAccounts(config, token)]);
      return { totals: byAccount(usage), ids: new Map(accounts.map((a) => [a.email, a.account_id])) };
    },
    render: ({ totals, ids }) =>
      totals.length === 0 ? (
        <p className="muted">{t("usage.empty")}</p>
      ) : (
        <div className="table-wrap" tabIndex={0} role="region" aria-label={t("usage.tableRegion")}>
          <table className="data-table admin-table admin-numbers">
            <caption className="sr-only">{t("usage.title")}</caption>
            <thead>
              <tr>
                <th scope="col">{t("usage.account")}</th>
                <th scope="col">{t("usage.days")}</th>
                <th scope="col">{t("usage.requests")}</th>
                <th scope="col">{t("usage.rows")}</th>
              </tr>
            </thead>
            <tbody>
              {totals.map((total) => {
                const id = ids.get(total.email);
                return (
                  <tr key={total.email}>
                    <th scope="row">{id ? <a href={`/admin/contas/${encodeURIComponent(id)}`}>{total.email}</a> : total.email}</th>
                    <td>{format.number(total.days)}</td>
                    <td>{format.number(total.requests)}</td>
                    <td>{format.number(total.rows)}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      ),
  });
}
