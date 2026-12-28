// Saída da administração: encerra a sessão no Keycloak e apaga só os cookies de /admin.
import { NextRequest } from "next/server";

import { ADMIN_CLIENT } from "@/lib/admin/config";
import { adminRedirect, guardPost, refuseAdmin } from "@/lib/admin/http";
import { ADMIN_SESSION } from "@/lib/admin/session";
import { endSession } from "@/lib/identity/oidc";
import { clearFlow, clearSession, readSession, sessionCookie } from "@/lib/identity/session";

export const dynamic = "force-dynamic";

export async function POST(request: NextRequest) {
  const guard = guardPost(request);
  if ("refused" in guard) return guard.refused;
  const { config } = guard;
  const session = await readSession(config, request.cookies.get(sessionCookie(config, ADMIN_SESSION))?.value, ADMIN_SESSION);
  if (session) {
    try {
      await endSession(config, session.rt, ADMIN_CLIENT);
    } catch (error) {
      console.warn("administração: fim de sessão falhou:", error instanceof Error ? error.message : "erro");
    }
  }
  const response = adminRedirect(`${config.portalUrl}/admin`, 303);
  clearSession(config, response, ADMIN_SESSION);
  clearFlow(config, response, ADMIN_SESSION);
  return response;
}

const refuse = refuseAdmin("POST");
export { refuse as GET, refuse as PUT, refuse as PATCH, refuse as DELETE, refuse as OPTIONS };
