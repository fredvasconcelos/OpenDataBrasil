// Leitura das telas de /admin, só no servidor: confere a chave da instância, a sessão e busca
// os dados com o token, que nunca chega ao navegador.
import { cookies } from "next/headers";
import { notFound, redirect } from "next/navigation";

import type { IdentityConfig } from "@/lib/identity/config";
import { needsRefresh, readSession, sessionCookie } from "@/lib/identity/session";

import { AdminApiError, adminErrorKey, getUser, type AdminErrorKey, type AdminUser } from "./api";
import { adminConfig, adminEnabled } from "./config";
import { ADMIN_SESSION } from "./session";

export type AdminView<T> =
  | { kind: "login" }
  | { kind: "problem"; code: AdminErrorKey }
  | { kind: "ok"; data: T; user: AdminUser };

export async function loadAdmin<T>(path: string, load: (config: IdentityConfig, token: string) => Promise<T>): Promise<AdminView<T>> {
  if (!adminEnabled()) notFound();
  const config = adminConfig();
  const session = await readSession(config, (await cookies()).get(sessionCookie(config, ADMIN_SESSION))?.value, ADMIN_SESSION);
  if (!session) return { kind: "login" };
  // Um Server Component não grava cookie: a renovação tem rota própria.
  if (needsRefresh(session)) redirect(`/admin/renovar?volta=${encodeURIComponent(path)}`);
  try {
    const [user, data] = await Promise.all([getUser(config, session.at), load(config, session.at)]);
    return { kind: "ok", data, user };
  } catch (error) {
    if (!(error instanceof AdminApiError)) throw error;
    return { kind: "problem", code: adminErrorKey(error.code) };
  }
}
