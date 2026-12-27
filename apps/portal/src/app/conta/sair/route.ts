// Saída: encerra a sessão no Keycloak (pela rede interna), apaga os cookies e volta ao início.
import { NextRequest } from "next/server";

import { identityConfig, identityEnabled } from "@/lib/identity/config";
import { errorJson, notFoundResponse, redirectTo, refuseMethod, sameOrigin } from "@/lib/identity/http";
import { endSession } from "@/lib/identity/oidc";
import { clearFlow, clearSession, readSession, sessionCookie } from "@/lib/identity/session";

export const dynamic = "force-dynamic";

export async function POST(request: NextRequest) {
  if (!identityEnabled()) return notFoundResponse();
  const config = identityConfig();
  if (!sameOrigin(config, request)) return errorJson("origem_recusada", 403);
  const session = await readSession(config, request.cookies.get(sessionCookie(config))?.value);
  if (session) {
    try {
      await endSession(config, session.rt);
    } catch (error) {
      // O cookie é apagado de qualquer forma; a sessão no Keycloak vence sozinha.
      console.warn("identidade: fim de sessão falhou:", error instanceof Error ? error.message : "erro");
    }
  }
  const response = redirectTo(`${config.portalUrl}/`, 303);
  clearSession(config, response);
  clearFlow(config, response);
  return response;
}

const refuse = refuseMethod("POST");
export { refuse as GET, refuse as PUT, refuse as PATCH, refuse as DELETE, refuse as OPTIONS };
