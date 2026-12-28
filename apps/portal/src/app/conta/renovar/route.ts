// Renovação pedida pela página /conta: um Server Component não grava cookie, e o refresh
// token é de uso único, então a troca acontece aqui e volta para a página.
import { NextRequest } from "next/server";

import { identityConfig, identityEnabled } from "@/lib/identity/config";
import { notFoundResponse, redirectTo, refuseMethod } from "@/lib/identity/http";
import { clearSession, needsRefresh, readSession, refreshSession, sessionCookie, writeSession } from "@/lib/identity/session";

export const dynamic = "force-dynamic";

export async function GET(request: NextRequest) {
  if (!identityEnabled()) return notFoundResponse();
  const config = identityConfig();
  const session = await readSession(config, request.cookies.get(sessionCookie(config))?.value);
  const account = `${config.portalUrl}/conta`;
  if (session && !needsRefresh(session)) return redirectTo(account);
  const renewed = session ? await refreshSession(config, session) : null;
  // Um token novo que já nasce perto do fim voltaria para cá sem parar: pede-se novo login.
  if (!renewed || needsRefresh(renewed)) {
    const response = redirectTo(`${account}?erro=expirada`);
    clearSession(config, response);
    return response;
  }
  const response = redirectTo(account);
  await writeSession(config, response, renewed);
  return response;
}

const refuse = refuseMethod("GET");
export { refuse as POST, refuse as PUT, refuse as PATCH, refuse as DELETE, refuse as OPTIONS };
