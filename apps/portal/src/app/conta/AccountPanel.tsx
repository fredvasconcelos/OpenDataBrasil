"use client";

import Link from "next/link";
import { useFormatter, useTranslations } from "next-intl";
import { useEffect, useState, type FormEvent } from "react";

import { errorKey, LABEL_MAX, type Account, type ApiKey, type CreatedKey, type ErrorKey } from "@/lib/identity/apiExterna";
import { isExternal } from "@/lib/links";

import { SignOutButton } from "./SignOutButton";

const VALIDITY_DAYS = [30, 90, 180, 365] as const;

type Where = "terms" | "create" | "keys";
type Answer = { data: { account: Account | null; created?: CreatedKey } } | { code: ErrorKey };

async function send(path: string, body: unknown): Promise<Answer> {
  try {
    const response = await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      cache: "no-store",
    });
    const data = await response.json().catch(() => null);
    if (response.ok && data) return { data };
    return { code: errorKey(String(data?.error?.code ?? "")) };
  } catch {
    return { code: "generico" };
  }
}

/**
 * Conta da API externa. As ações devolvem a conta atualizada, sem recarregar a página: a
 * chave recém-criada vive só no estado deste componente (nada de cookie, URL ou
 * armazenamento do navegador).
 */
export function AccountPanel({ initialAccount, contactUrl }: { initialAccount: Account; contactUrl: string | null }) {
  const t = useTranslations("conta");
  const docs = useTranslations("apiDocs");
  const format = useFormatter();
  const [account, setAccount] = useState(initialAccount);
  const [created, setCreated] = useState<(CreatedKey & { label: string }) | null>(null);
  const [copy, setCopy] = useState<"idle" | "copied" | "failed">("idle");
  const [confirming, setConfirming] = useState<string | null>(null);
  const [pending, setPending] = useState(false);
  const [failure, setFailure] = useState<{ where: Where; code: ErrorKey } | null>(null);
  const [ended, setEnded] = useState(false);
  const [stale, setStale] = useState(false);
  const [announcement, setAnnouncement] = useState("");
  // Destino do foco depois de uma ação, quando o controle usado deixa de existir.
  const [focus, setFocus] = useState<{ id: string } | null>(null);
  useEffect(() => {
    if (focus) document.getElementById(focus.id)?.focus();
  }, [focus]);

  const termsVersion = account.terms.required_version;
  const termsPending = termsVersion !== null && account.terms.accepted_version !== termsVersion;
  const suspended = account.status !== "ativa";
  const blocked = suspended ? t("errors.conta_suspensa") : termsPending ? t("create.blockedTerms") : null;

  async function act(where: Where, path: string, body: unknown) {
    if (pending) return null;
    setPending(true);
    setFailure(null);
    setAnnouncement("");
    const answer = await send(path, body);
    setPending(false);
    if ("code" in answer) {
      if (answer.code === "token_invalido") {
        setEnded(true);
        setFocus({ id: "conta-encerrada" });
      } else setFailure({ where, code: answer.code });
      return null;
    }
    setStale(answer.data.account === null);
    if (answer.data.account) setAccount(answer.data.account);
    return answer.data;
  }

  async function accept(event: FormEvent) {
    event.preventDefault();
    if (!(await act("terms", "/conta/termos", { version: termsVersion }))) return;
    setAnnouncement(t("terms.accepted"));
    setFocus({ id: "conta-criar" });
  }

  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const label = String(form.get("label") ?? "").trim();
    const data = await act("create", "/conta/chaves", { label, days: Number(form.get("days")) });
    if (!data?.created) return;
    setCopy("idle");
    setCreated({ ...data.created, label });
    setFocus({ id: "conta-nova" });
  }

  async function revoke(key: ApiKey) {
    const data = await act("keys", `/conta/chaves/${key.prefix}/revogar`, { reason: null });
    setConfirming(null);
    if (!data) {
      // O botão de confirmar sumiu: o foco volta ao de revogar, salvo se a sessão terminou.
      setFocus((current) => (current?.id === "conta-encerrada" ? current : { id: `revogar-${key.prefix}` }));
      return;
    }
    if (created?.prefix === key.prefix) setCreated(null);
    setAnnouncement(t("keys.revoked", { label: key.label }));
    setFocus({ id: "conta-chaves" });
  }

  async function copyKey(value: string) {
    try {
      await navigator.clipboard.writeText(value);
      setCopy("copied");
    } catch {
      // Sem acesso à área de transferência: a chave fica selecionada para copiar à mão.
      const node = document.getElementById("conta-segredo");
      if (node) window.getSelection()?.selectAllChildren(node);
      setCopy("failed");
    }
  }

  const alert = (where: Where) =>
    failure?.where === where ? (
      <p className="table-alert is-danger" role="alert">
        {t(`errors.${failure.code}`)}
      </p>
    ) : null;
  // No cadastro aberto o nome nasce igual ao e-mail (até 120 caracteres): mostra um só.
  const named = account.display_name !== account.email.slice(0, 120);
  const date = (value: string) => format.dateTime(new Date(value), { dateStyle: "short" });
  const contact = contactUrl ? (
    <a href={contactUrl} {...(isExternal(contactUrl) ? { target: "_blank", rel: "noopener noreferrer" } : {})}>
      {t("contact")}
    </a>
  ) : null;

  return (
    <>
      <p className="sr-only" role="status">
        {announcement}
      </p>

      <div className="conta-user">
        <p>
          <strong>{named ? account.display_name : account.email}</strong>
          {named ? <span className="muted"> {account.email}</span> : null}
        </p>
        <SignOutButton />
      </div>

      {ended ? (
        <div className="table-alert is-danger" role="alert" id="conta-encerrada" tabIndex={-1}>
          {t("errors.token_invalido")} <a href="/conta/entrar">{t("signIn")}</a>
        </div>
      ) : null}
      {suspended ? (
        <p className="table-alert is-danger" role="alert">
          {t("errors.conta_suspensa")} {contact}
        </p>
      ) : null}
      {stale ? (
        <p className="table-alert is-warning" role="status">
          {t("stale")} <a href="/conta">{t("reload")}</a>
        </p>
      ) : null}

      <section aria-labelledby="conta-uso">
        <h2 id="conta-uso">{t("usage.title")}</h2>
        <dl className="conta-facts">
          <div>
            <dt>{t("usage.plan")}</dt>
            <dd>{account.plan}</dd>
          </div>
          <div>
            <dt>{t("usage.requestsToday")}</dt>
            <dd>
              {t("usage.of", {
                used: format.number(account.usage_today.requests),
                limit: format.number(account.quotas.requests_per_day),
              })}
            </dd>
          </div>
          <div>
            <dt>{t("usage.rowsToday")}</dt>
            <dd>
              {t("usage.of", {
                used: format.number(account.usage_today.rows),
                limit: format.number(account.quotas.rows_per_day),
              })}
            </dd>
          </div>
          <div>
            <dt>{t("usage.perMinute")}</dt>
            <dd>
              {t("usage.perMinuteValue", {
                limit: format.number(account.quotas.requests_per_minute),
                burst: format.number(account.quotas.burst),
              })}
            </dd>
          </div>
        </dl>
      </section>

      {termsPending ? (
        <section className="card" aria-labelledby="conta-termos">
          <h2 id="conta-termos">{t("terms.title")}</h2>
          <p>
            {t("terms.text", { version: termsVersion })} {contact}
          </p>
          <p>
            <Link href="/termos">{t("terms.read")}</Link>
          </p>
          {alert("terms")}
          <form onSubmit={accept} className="conta-actions">
            <label className="conta-check">
              <input type="checkbox" required />
              {t("terms.check", { version: termsVersion })}
            </label>
            <button type="submit" className="primary" aria-busy={pending}>
              {t("terms.accept")}
            </button>
          </form>
        </section>
      ) : null}

      <section aria-labelledby="conta-criar">
        <h2 id="conta-criar" tabIndex={-1}>
          {t("create.title")}
        </h2>
        {created ? (
          <div
            id="conta-nova"
            className="card conta-secret"
            role="group"
            tabIndex={-1}
            aria-labelledby="conta-nova-titulo"
            aria-describedby="conta-nova-aviso"
          >
            <h3 id="conta-nova-titulo">{t("created.title", { label: created.label })}</h3>
            <p id="conta-nova-aviso" className="table-alert is-warning">
              {t("created.warning")}
            </p>
            <code id="conta-segredo" className="support-pix-key">
              {created.key}
            </code>
            <p>{t("created.usage")}</p>
            <code className="support-pix-key">{t("created.header")}</code>
            <p className="muted small">{t("created.expires", { date: date(created.expires_at) })}</p>
            <div className="conta-actions">
              <button type="button" className="primary" onClick={() => copyKey(created.key)}>
                {t("created.copy")}
              </button>
              <button
                type="button"
                onClick={() => {
                  setCreated(null);
                  setFocus({ id: "conta-criar" });
                }}
              >
                {t("created.done")}
              </button>
              <span role="status" className="support-copy-status">
                {copy === "copied" ? t("created.copied") : ""}
              </span>
            </div>
            {copy === "failed" ? (
              <p className="table-alert is-danger" role="alert">
                {t("created.copyFailed")}
              </p>
            ) : null}
          </div>
        ) : (
          <>
            {alert("create")}
            <form onSubmit={create} className="conta-fields" autoComplete="off">
              <label className="conta-field">
                {t("create.label")}
                <input
                  type="text"
                  name="label"
                  required
                  pattern=".*\S.*"
                  maxLength={LABEL_MAX}
                  aria-describedby="conta-nome-dica"
                />
              </label>
              <label className="conta-field">
                {t("create.validity")}
                <select name="days" defaultValue={365}>
                  {VALIDITY_DAYS.map((days) => (
                    <option key={days} value={days}>
                      {t("create.days", { days })}
                    </option>
                  ))}
                </select>
              </label>
              <button
                type="submit"
                className="primary"
                disabled={blocked !== null || ended}
                aria-busy={pending}
                aria-describedby={blocked ? "conta-bloqueio" : undefined}
              >
                {t("create.submit")}
              </button>
            </form>
            <p id="conta-nome-dica" className="muted small">
              {t("create.hint")}
            </p>
            {blocked ? (
              <p id="conta-bloqueio" className="muted">
                {blocked}
              </p>
            ) : null}
          </>
        )}
      </section>

      <section aria-labelledby="conta-chaves">
        <h2 id="conta-chaves" tabIndex={-1}>
          {t("keys.title")}
        </h2>
        <p>
          <Link href="/api/documentacao">{docs("accountLink")}</Link>
        </p>
        {alert("keys")}
        {account.keys.length === 0 ? (
          <p className="muted">{t("keys.empty")}</p>
        ) : (
          <div className="table-wrap" tabIndex={0} role="region" aria-label={t("keys.tableRegion")}>
            <table className="data-table conta-keys" aria-labelledby="conta-chaves">
              <thead>
                <tr>
                  {(["label", "prefix", "state", "created", "expires", "lastUsed", "action"] as const).map((column) => (
                    <th key={column} scope="col">
                      {t(`keys.columns.${column}`)}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {account.keys.map((key) => (
                  <tr key={key.prefix}>
                    <th scope="row">{key.label}</th>
                    <td>
                      <code>{key.prefix}</code>
                    </td>
                    <td>
                      <span className={`status ${key.state === "active" ? "ok" : "pending"}`}>
                        {t(`keys.states.${key.state}`)}
                      </span>
                    </td>
                    <td>{date(key.created_at)}</td>
                    <td>{date(key.expires_at)}</td>
                    <td>{key.last_used_at ? date(key.last_used_at) : t("keys.never")}</td>
                    <td>
                      {key.state !== "active" ? (
                        key.revoked_at ? (
                          t("keys.revokedOn", { date: date(key.revoked_at) })
                        ) : null
                      ) : confirming === key.prefix ? (
                        <div className="conta-confirm">
                          <p id={`aviso-${key.prefix}`}>{t("keys.confirmText")}</p>
                          <div className="conta-actions">
                            <button
                              type="button"
                              id={`confirmar-${key.prefix}`}
                              className="primary"
                              aria-busy={pending}
                              aria-label={t("keys.confirmLabel", { label: key.label, prefix: key.prefix })}
                              aria-describedby={`aviso-${key.prefix}`}
                              onClick={() => revoke(key)}
                            >
                              {t("keys.confirm")}
                            </button>
                            <button
                              type="button"
                              onClick={() => {
                                setConfirming(null);
                                setFocus({ id: `revogar-${key.prefix}` });
                              }}
                            >
                              {t("keys.cancel")}
                            </button>
                          </div>
                        </div>
                      ) : (
                        <button
                          type="button"
                          id={`revogar-${key.prefix}`}
                          disabled={ended}
                          aria-label={t("keys.revokeLabel", { label: key.label, prefix: key.prefix })}
                          onClick={() => {
                            setConfirming(key.prefix);
                            setFocus({ id: `confirmar-${key.prefix}` });
                          }}
                        >
                          {t("keys.revoke")}
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </>
  );
}
