import { getFormatter, getTranslations } from "next-intl/server";

import { EMAIL_MAX, getPlans, listAccounts, NAME_MAX } from "@/lib/admin/api";

import { adminScreen, type Query } from "./AdminScreen";
import { PostForm } from "./PostForm";
import { StatusConfirm } from "./StatusConfirm";

export const dynamic = "force-dynamic";

const COLUMNS = ["name", "email", "plan", "status", "created", "keys", "action"] as const;

export default async function AdminAccountsPage({ searchParams }: { searchParams: Promise<Query> }) {
  const t = await getTranslations("admin");
  const format = await getFormatter();
  return adminScreen({
    path: "/admin",
    section: "accounts",
    query: await searchParams,
    load: async (config, token) => {
      const [accounts, plans] = await Promise.all([listAccounts(config, token), getPlans(config, token)]);
      return { accounts, plans: plans.plans };
    },
    render: ({ accounts, plans }) => (
      <>
        <section aria-labelledby="admin-contas">
          <h2 id="admin-contas">{t("accounts.title")}</h2>
          {accounts.length === 0 ? (
            <p className="muted">{t("accounts.empty")}</p>
          ) : (
            <div className="table-wrap" tabIndex={0} role="region" aria-label={t("accounts.tableRegion")}>
              <table className="data-table admin-table" aria-labelledby="admin-contas">
                <thead>
                  <tr>
                    {COLUMNS.map((column) => (
                      <th key={column} scope="col">
                        {t(`accounts.columns.${column}`)}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {accounts.map((account) => (
                    <tr key={account.account_id}>
                      <th scope="row">
                        <a href={`/admin/contas/${encodeURIComponent(account.account_id)}`}>{account.display_name}</a>
                      </th>
                      <td>{account.email}</td>
                      <td>{account.plan}</td>
                      <td>
                        <span className={`status ${account.status === "ativa" ? "ok" : "pending"}`}>
                          {t(`accounts.states.${account.status}`)}
                        </span>
                      </td>
                      <td>{format.dateTime(new Date(account.created_at), { dateStyle: "short" })}</td>
                      <td>{format.number(account.active_keys)}</td>
                      <td>
                        <StatusConfirm account={account} back="/admin" />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>

        <section aria-labelledby="admin-criar">
          <h2 id="admin-criar">{t("create.title")}</h2>
          <PostForm action="/admin/acoes/conta" className="conta-fields">
            <label className="conta-field">
              {t("create.email")}
              <input type="email" name="email" required maxLength={EMAIL_MAX} autoComplete="off" />
            </label>
            <label className="conta-field">
              {t("create.name")}
              <input type="text" name="display_name" required pattern=".*\S.*" maxLength={NAME_MAX} autoComplete="off" />
            </label>
            <label className="conta-field">
              {t("create.plan")}
              <select name="plan" required>
                {plans.map((plan) => (
                  <option key={plan.name} value={plan.name}>
                    {plan.name}
                  </option>
                ))}
              </select>
            </label>
            <button type="submit" className="primary">
              {t("create.submit")}
            </button>
          </PostForm>
        </section>
      </>
    ),
  });
}
