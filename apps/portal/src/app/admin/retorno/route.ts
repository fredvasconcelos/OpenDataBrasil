// Volta do Keycloak: confere o state, troca o código no servidor e só abre a sessão se o
// token tiver o segundo fator e o papel odb-admin.
import { NextRequest } from "next/server";

import { adminConfig, adminEnabled, ADMIN_CLIENT } from "@/lib/admin/config";
import { adminRedirect, refuseAdmin } from "@/lib/admin/http";
import { AdminAccessError, ADMIN_SESSION, assertAdmin } from "@/lib/admin/session";
import { notFoundResponse } from "@/lib/identity/http";
import { endSession, exchangeCode } from "@/lib/identity/oidc";
import { clearFlow, clearSession, readFlow, writeSession } from "@/lib/identity/session";

export const dynamic = "force-dynamic";

export async function GET(request: NextRequest) {
  if (!adminEnabled()) return notFoundResponse();
  const config = adminConfig();
  const flow = await readFlow(config, request.cookies.get(ADMIN_SESSION.flowName)?.value, ADMIN_SESSION);
  const code = request.nextUrl.searchParams.get("code");
  const state = request.nextUrl.searchParams.get("state");

  let problem = "login";
  if (flow && code && state === flow.state) {
    try {
      const session = await exchangeCode(config, { code, verifier: flow.verifier, nonce: flow.nonce }, ADMIN_CLIENT);
      try {
        assertAdmin(session);
      } catch (refusal) {
        // Encerra o login no Keycloak: senão a mesma pessoa voltaria sozinha, sem poder trocar.
        await endSession(config, session.rt, ADMIN_CLIENT).catch(() => {});
        throw refusal;
      }
      const signedIn = adminRedirect(`${config.portalUrl}/admin`);
      await writeSession(config, signedIn, session, ADMIN_SESSION);
      clearFlow(config, signedIn, ADMIN_SESSION);
      return signedIn;
    } catch (error) {
      if (error instanceof AdminAccessError) problem = error.code;
      console.warn("administração: login não concluído:", error instanceof Error ? error.message : "erro");
    }
  }
  const response = adminRedirect(`${config.portalUrl}/admin?erro=${problem}`);
  clearSession(config, response, ADMIN_SESSION);
  clearFlow(config, response, ADMIN_SESSION);
  return response;
}

const refuse = refuseAdmin("GET");
export { refuse as POST, refuse as PUT, refuse as PATCH, refuse as DELETE, refuse as OPTIONS };
