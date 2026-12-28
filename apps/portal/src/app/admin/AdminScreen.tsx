import { getTranslations } from "next-intl/server";
import type { ReactNode } from "react";

import { ADMIN_ERRORS, type AdminErrorKey } from "@/lib/admin/api";
import { NOTICES } from "@/lib/admin/http";
import { loadAdmin } from "@/lib/admin/load";
import type { IdentityConfig } from "@/lib/identity/config";

const SECTIONS = [
  { id: "accounts", href: "/admin" },
  { id: "usage", href: "/admin/uso" },
  { id: "plans", href: "/admin/planos" },
  { id: "audit", href: "/admin/auditoria" },
] as const;

export type Section = (typeof SECTIONS)[number]["id"];

export interface Query {
  aviso?: string;
  erro?: string;
}

/**
 * Moldura das telas de /admin: entrada, falha da API ou o conteúdo, com navegação, quem está
 * logado e o aviso da última ação. É uma função (e não um componente) para a página esperar
 * os dados.
 */
export async function adminScreen<T>({
  path,
  section,
  title,
  query,
  load,
  render,
}: {
  path: string;
  section: Section;
  title?: string;
  query: Query;
  load: (config: IdentityConfig, token: string) => Promise<T>;
  render: (data: T) => ReactNode;
}) {
  const view = await loadAdmin(path, load);
  const t = await getTranslations("admin");
  const error = (ADMIN_ERRORS as readonly string[]).includes(query.erro ?? "") ? (query.erro as AdminErrorKey) : null;
  const notice = query.aviso && NOTICES.includes(query.aviso) ? (query.aviso as "conta_criada") : null;

  const signOut = (
    <form method="post" action="/admin/sair">
      <button type="submit">{t("signOut")}</button>
    </form>
  );
  const alert = (code: AdminErrorKey) => (
    <p className="table-alert is-danger" role="alert" tabIndex={-1} autoFocus>
      {t(`errors.${code}`)}
    </p>
  );

  return (
    <main className="page page-wide conta-page admin-page">
      <section className="page-intro">
        <p className="eyebrow">{t("eyebrow")}</p>
        <h1>{view.kind === "ok" && title ? title : t("title")}</h1>
      </section>

      {view.kind === "login" ? (
        <>
          {error ? alert(error) : null}
          <p>{t("invite")}</p>
          <div className="conta-actions">
            {/* Rota que redireciona ao Keycloak: <a> comum, sem pré-carregamento do Next. */}
            <a className="btn-primary" href="/admin/entrar">
              {t("signIn")}
            </a>
          </div>
        </>
      ) : view.kind === "problem" ? (
        <>
          {alert(view.code)}
          <div className="conta-actions">
            {view.code === "token_invalido" ? (
              <a className="btn-primary" href="/admin/entrar">
                {t("signIn")}
              </a>
            ) : (
              <a className="btn-outline" href={path}>
                {t("retry")}
              </a>
            )}
            {signOut}
          </div>
        </>
      ) : (
        <>
          <div className="conta-user">
            <nav className="admin-nav" aria-label={t("navigation")}>
              {SECTIONS.map((item) => (
                <a key={item.id} href={item.href} aria-current={item.id === section ? "page" : undefined}>
                  {t(`sections.${item.id}`)}
                </a>
              ))}
            </nav>
            <div className="conta-actions">
              <p className="muted">{t("signedInAs", { username: view.user.username })}</p>
              {signOut}
            </div>
          </div>
          {error ? alert(error) : null}
          {notice ? (
            <p className="table-alert is-success" role="status" tabIndex={-1} autoFocus>
              {t(`notices.${notice}`)}
            </p>
          ) : null}
          {render(view.data)}
        </>
      )}
    </main>
  );
}
