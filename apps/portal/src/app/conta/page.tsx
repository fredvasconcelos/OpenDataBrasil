import type { Metadata } from "next";
import Link from "next/link";
import { cookies } from "next/headers";
import { notFound, redirect } from "next/navigation";
import { getTranslations } from "next-intl/server";

import { ApiExternaError, errorKey, getAccount, type Account, type ErrorKey } from "@/lib/identity/apiExterna";
import { identityConfig, identityEnabled } from "@/lib/identity/config";
import { needsRefresh, readSession, sessionCookie } from "@/lib/identity/session";
import { CONTACT_URL, isExternal } from "@/lib/links";

import { AccountPanel } from "./AccountPanel";
import { SignOutButton } from "./SignOutButton";

export const dynamic = "force-dynamic";

export async function generateMetadata(): Promise<Metadata> {
  if (!identityEnabled()) return {};
  const t = await getTranslations("conta");
  return { title: t("metaTitle"), description: t("lead"), robots: { index: false, follow: false } };
}

// "Minhas chaves" (ADR-0066, E4c): entrada pelo Keycloak e, com sessão, plano, uso do dia,
// termos e chaves. Os tokens ficam no cookie cifrado e só o servidor chama a api-externa.
export default async function ContaPage({ searchParams }: { searchParams: Promise<{ erro?: string }> }) {
  if (!identityEnabled()) notFound();
  const config = identityConfig();
  const session = await readSession(config, (await cookies()).get(sessionCookie(config))?.value);
  const { erro } = await searchParams;

  let account: Account | null = null;
  let problem: ErrorKey | "login" | "expirada" | null = erro === "login" || erro === "expirada" ? erro : null;
  if (session) {
    // Um Server Component não grava cookie: a renovação tem rota própria.
    if (needsRefresh(session)) redirect("/conta/renovar");
    try {
      account = await getAccount(config, session.at);
      problem = null;
    } catch (error) {
      if (!(error instanceof ApiExternaError)) throw error;
      problem = errorKey(error.code);
    }
  }

  const t = await getTranslations("conta");
  const docs = await getTranslations("apiDocs");
  const signIn = !session || problem === "token_invalido";
  return (
    <main className="page page-wide conta-page">
      <section className="page-intro">
        <h1>{t("title")}</h1>
        <p className="lead">{t("lead")}</p>
      </section>

      {account ? (
        <AccountPanel initialAccount={account} contactUrl={CONTACT_URL} />
      ) : (
        <>
          {problem ? (
            <p className="table-alert is-danger" role="alert">
              {t(`errors.${problem}`)}
            </p>
          ) : null}
          {session ? null : <p>{t("invite")}</p>}
          <p>
            <Link href="/api/documentacao">{docs("accountLink")}</Link>
          </p>
          <div className="conta-actions">
            {signIn ? (
              // Rota que redireciona ao Keycloak: <a> comum, sem pré-carregamento do Next.
              <a className="btn-primary" href="/conta/entrar">
                {t("signIn")}
              </a>
            ) : (
              <a className="btn-outline" href="/conta">
                {t("retry")}
              </a>
            )}
            {session ? (
              <SignOutButton />
            ) : (
              <a className="btn-outline" href="/conta/entrar?cadastro=1">
                {t("signUp")}
              </a>
            )}
            {CONTACT_URL ? (
              <a
                className="btn-outline"
                href={CONTACT_URL}
                {...(isExternal(CONTACT_URL) ? { target: "_blank", rel: "noopener noreferrer" } : {})}
              >
                {t("contact")}
              </a>
            ) : null}
          </div>
        </>
      )}
    </main>
  );
}
