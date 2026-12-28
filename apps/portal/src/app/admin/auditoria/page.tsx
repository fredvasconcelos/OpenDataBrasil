import { getFormatter, getTranslations } from "next-intl/server";

import { AUDIT_LIMITS, listAudit } from "@/lib/admin/api";

import { adminScreen, type Query } from "../AdminScreen";

export const dynamic = "force-dynamic";

const COLUMNS = ["at", "actor", "action", "email", "prefix", "detail"] as const;

const detailText = (detail: unknown) => (detail == null ? "" : typeof detail === "string" ? detail : JSON.stringify(detail));

export default async function AdminAuditPage({ searchParams }: { searchParams: Promise<Query & { limite?: string }> }) {
  const query = await searchParams;
  const limit = query.limite === String(AUDIT_LIMITS[1]) ? AUDIT_LIMITS[1] : AUDIT_LIMITS[0];
  const t = await getTranslations("admin");
  const format = await getFormatter();
  return adminScreen({
    path: limit === AUDIT_LIMITS[0] ? "/admin/auditoria" : `/admin/auditoria?limite=${limit}`,
    section: "audit",
    title: t("audit.title"),
    query,
    load: (config, token) => listAudit(config, token, limit),
    render: (events) => (
      <>
        <nav className="admin-nav" aria-label={t("audit.limit")}>
          {AUDIT_LIMITS.map((value) => (
            <a key={value} href={`/admin/auditoria?limite=${value}`} aria-current={value === limit ? "true" : undefined}>
              {t("audit.last", { count: value })}
            </a>
          ))}
        </nav>
        {events.length === 0 ? (
          <p className="muted">{t("audit.empty")}</p>
        ) : (
          <div className="table-wrap" tabIndex={0} role="region" aria-label={t("audit.tableRegion")}>
            <table className="data-table admin-table">
              <caption className="sr-only">{t("audit.title")}</caption>
              <thead>
                <tr>
                  {COLUMNS.map((column) => (
                    <th key={column} scope="col">
                      {t(`audit.columns.${column}`)}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {events.map((event) => (
                  <tr key={event.event_id}>
                    <th scope="row">{format.dateTime(new Date(event.at), { dateStyle: "short", timeStyle: "medium" })}</th>
                    <td>{event.actor}</td>
                    <td>
                      <code>{event.action}</code>
                    </td>
                    <td>{event.email}</td>
                    <td>{event.prefix ? <code>{event.prefix}</code> : null}</td>
                    <td className="admin-wrap">{detailText(event.detail)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </>
    ),
  });
}
