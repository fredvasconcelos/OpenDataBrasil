"use client";

import { useRouter } from "next/navigation";
import { useFormatter, useTranslations } from "next-intl";
import { useEffect, useRef, useState, type FormEvent } from "react";

import { adminErrorKey, type AdminErrorKey } from "@/lib/admin/api";
import { LABEL_MAX, type CreatedKey } from "@/lib/identity/apiExterna";

const VALIDITY_DAYS = [30, 90, 180, 365] as const;

/**
 * Emissão de chave para a conta. A chave vive só no estado deste componente (nada de cookie,
 * URL ou armazenamento); a lista de chaves é relida no servidor.
 */
export function IssueKey({ email }: { email: string }) {
  const t = useTranslations("admin.issue");
  const te = useTranslations("admin.errors");
  const format = useFormatter();
  const router = useRouter();
  const [created, setCreated] = useState<(CreatedKey & { label: string }) | null>(null);
  const [failure, setFailure] = useState<AdminErrorKey | null>(null);
  const [pending, setPending] = useState(false);
  const [copy, setCopy] = useState<"idle" | "copied" | "failed">("idle");
  const card = useRef<HTMLDivElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const [returning, setReturning] = useState(false);
  useEffect(() => {
    if (created) card.current?.focus();
    else if (returning) heading.current?.focus();
  }, [created, returning]);

  async function issue(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending) return;
    const form = new FormData(event.currentTarget);
    const label = String(form.get("label") ?? "").trim();
    setPending(true);
    setFailure(null);
    try {
      const response = await fetch("/admin/chaves", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email, label, days: Number(form.get("days")) }),
        cache: "no-store",
      });
      const data = await response.json().catch(() => null);
      if (response.ok && data?.created) {
        setCopy("idle");
        setCreated({ ...data.created, label });
        router.refresh();
      } else setFailure(adminErrorKey(String(data?.error?.code ?? "")));
    } catch {
      setFailure("generico");
    }
    setPending(false);
  }

  async function copyKey(value: string) {
    try {
      await navigator.clipboard.writeText(value);
      setCopy("copied");
    } catch {
      // Sem acesso à área de transferência: a chave fica selecionada para copiar à mão.
      const node = document.getElementById("admin-segredo");
      if (node) window.getSelection()?.selectAllChildren(node);
      setCopy("failed");
    }
  }

  return (
    <section aria-labelledby="admin-emitir">
      <h2 id="admin-emitir" ref={heading} tabIndex={-1}>
        {t("title")}
      </h2>
      {created ? (
        <div ref={card} className="card conta-secret" role="group" tabIndex={-1} aria-labelledby="admin-nova-titulo" aria-describedby="admin-nova-aviso">
          <h3 id="admin-nova-titulo">{t("createdTitle", { label: created.label })}</h3>
          <p id="admin-nova-aviso" className="table-alert is-warning">
            {t("warning")}
          </p>
          <code id="admin-segredo" className="support-pix-key">
            {created.key}
          </code>
          <p className="muted small">{t("expires", { date: format.dateTime(new Date(created.expires_at), { dateStyle: "short" }) })}</p>
          <div className="conta-actions">
            <button type="button" className="primary" onClick={() => copyKey(created.key)}>
              {t("copy")}
            </button>
            <button
              type="button"
              onClick={() => {
                setCreated(null);
                setReturning(true);
              }}
            >
              {t("done")}
            </button>
            <span role="status" className="support-copy-status">
              {copy === "copied" ? t("copied") : ""}
            </span>
          </div>
          {copy === "failed" ? (
            <p className="table-alert is-danger" role="alert">
              {t("copyFailed")}
            </p>
          ) : null}
        </div>
      ) : (
        <>
          {failure ? (
            <p className="table-alert is-danger" role="alert">
              {te(failure)} {failure === "token_invalido" ? <a href="/admin/entrar">{t("signIn")}</a> : null}
            </p>
          ) : null}
          <form onSubmit={issue} className="conta-fields" autoComplete="off">
            <label className="conta-field">
              {t("label")}
              <input type="text" name="label" required pattern=".*\S.*" maxLength={LABEL_MAX} />
            </label>
            <label className="conta-field">
              {t("validity")}
              <select name="days" defaultValue={365}>
                {VALIDITY_DAYS.map((days) => (
                  <option key={days} value={days}>
                    {t("days", { days })}
                  </option>
                ))}
              </select>
            </label>
            <button type="submit" className="primary" aria-busy={pending}>
              {t("submit")}
            </button>
            <span role="status" className="muted small">
              {pending ? t("sending") : ""}
            </span>
          </form>
        </>
      )}
    </section>
  );
}
