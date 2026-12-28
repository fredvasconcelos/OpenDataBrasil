import { notFound } from "next/navigation";
import { getFormatter, getTranslations } from "next-intl/server";

import { ACCOUNT_ID_PATTERN, getPlans, keyState, listAccounts, listKeys, listUsage } from "@/lib/admin/api";

import { adminScreen, type Query } from "../../AdminScreen";
import { Confirm } from "../../Confirm";
import { IssueKey } from "../../IssueKey";
import { PostForm } from "../../PostForm";
import { StatusConfirm } from "../../StatusConfirm";

export const dynamic = "force-dynamic";

const COLUMNS = ["label", "prefix", "state", "created", "expires", "lastUsed", "action"] as const;

// O endereço leva o identificador da conta, não o e-mail: dado pessoal fora da URL e do log.
export default async function AdminAccountPage({
  params,
  searchParams,
}: {
  params: Promise<{ id: string }>;
  searchParams: Promise<Query>;
}) {
  const { id } = await params;
  if (!ACCOUNT_ID_PATTERN.test(id)) notFound();
  const path = `/admin/contas/${id}`;
  const t = await getTranslations("admin");
  const format = await getFormatter();
  const date = (value: string) => format.dateTime(new Date(value), { dateStyle: "short" });
  // O dia do uso é uma data sem hora: formatada em UTC para não recuar um dia.
  const day = (value: string) => format.dateTime(new Date(`${value}T00:00:00Z`), { dateStyle: "short", timeZone: "UTC" });
  return adminScreen({
    path,
    section: "accounts",
    title: t("account.title"),
    query: await searchParams,
    load: async (config, token) => {
      const account = (await listAccounts(config, token)).find((a) => a.account_id === id);
      if (!account) return null;
      const [keys, plans, usage] = await Promise.all([
        listKeys(config, token, account.email),
        getPlans(config, token),
        listUsage(config, token),
      ]);
      return {
        account,
        keys,
        plans: plans.plans,
        usage: usage.filter((u) => u.email === account.email).toSorted((a, b) => b.day.localeCompare(a.day)),
      };
    },
    render: (data) => {
      if (!data) {
        return (
          <p className="table-alert is-danger" role="alert">
            {t("errors.conta_inexistente")} <a href="/admin">{t("account.back")}</a>
          </p>
        );
      }
      const { account, keys, plans, usage } = data;
      return (
        <>
          <section aria-labelledby="admin-conta">
            <h2 id="admin-conta">{account.display_name}</h2>
            <dl className="conta-facts">
              <div>
                <dt>{t("accounts.columns.email")}</dt>
                <dd>{account.email}</dd>
              </div>
              <div>
                <dt>{t("accounts.columns.plan")}</dt>
                <dd>{account.plan}</dd>
              </div>
              <div>
                <dt>{t("accounts.columns.status")}</dt>
                <dd>{t(`accounts.states.${account.status}`)}</dd>
              </div>
              <div>
                <dt>{t("accounts.columns.created")}</dt>
                <dd>{date(account.created_at)}</dd>
              </div>
            </dl>
          </section>

          <section aria-labelledby="admin-gerir">
            <h2 id="admin-gerir">{t("account.manage")}</h2>
            <PostForm action="/admin/acoes/plano" className="conta-fields">
              <input type="hidden" name="email" value={account.email} />
              <input type="hidden" name="volta" value={path} />
              <label className="conta-field">
                {t("account.plan")}
                <select name="plan" defaultValue={account.plan}>
                  {plans.map((plan) => (
                    <option key={plan.name} value={plan.name}>
                      {plan.name}
                    </option>
                  ))}
                </select>
              </label>
              <button type="submit" className="primary">
                {t("account.changePlan")}
              </button>
            </PostForm>
            <StatusConfirm account={account} back={path} />
          </section>

          <section aria-labelledby="admin-chaves">
            <h2 id="admin-chaves">{t("keys.title")}</h2>
            {keys.length === 0 ? (
              <p className="muted">{t("keys.empty")}</p>
            ) : (
              <div className="table-wrap" tabIndex={0} role="region" aria-label={t("keys.tableRegion")}>
                <table className="data-table admin-table" aria-labelledby="admin-chaves">
                  <thead>
                    <tr>
                      {COLUMNS.map((column) => (
                        <th key={column} scope="col">
                          {t(`keys.columns.${column}`)}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {keys.map((key) => {
                      const state = keyState(key);
                      return (
                        <tr key={key.prefix}>
                          <th scope="row">{key.label}</th>
                          <td>
                            <code>{key.prefix}</code>
                          </td>
                          <td>
                            <span className={`status ${state === "active" ? "ok" : "pending"}`}>{t(`keys.states.${state}`)}</span>
                          </td>
                          <td>{date(key.created_at)}</td>
                          <td>{date(key.expires_at)}</td>
                          <td>{key.last_used_at ? date(key.last_used_at) : t("keys.never")}</td>
                          <td>
                            {state === "active" ? (
                              <Confirm
                                id={`revogar-${key.prefix}`}
                                action="/admin/acoes/revogar"
                                hidden={{ prefix: key.prefix, volta: path }}
                                open={t("revoke.open")}
                                context={t("revoke.context", { label: key.label, prefix: key.prefix })}
                                warning={t("revoke.warning")}
                                submit={t("revoke.submit")}
                              />
                            ) : key.revoked_at ? (
                              <>
                                {t("keys.revokedOn", { date: date(key.revoked_at) })}
                                {key.revoked_reason ? <span className="admin-note">{key.revoked_reason}</span> : null}
                              </>
                            ) : null}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          {account.status === "ativa" ? <IssueKey email={account.email} /> : <p className="muted">{t("issue.blocked")}</p>}

          <section aria-labelledby="admin-uso">
            <h2 id="admin-uso">{t("usage.accountTitle")}</h2>
            {usage.length === 0 ? (
              <p className="muted">{t("usage.empty")}</p>
            ) : (
              <div className="table-wrap" tabIndex={0} role="region" aria-label={t("usage.tableRegion")}>
                <table className="data-table admin-table admin-numbers" aria-labelledby="admin-uso">
                  <thead>
                    <tr>
                      <th scope="col">{t("usage.day")}</th>
                      <th scope="col">{t("usage.requests")}</th>
                      <th scope="col">{t("usage.rows")}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {usage.map((u) => (
                      <tr key={u.day}>
                        <th scope="row">{day(u.day)}</th>
                        <td>{format.number(u.requests)}</td>
                        <td>{format.number(u.rows)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        </>
      );
    },
  });
}
