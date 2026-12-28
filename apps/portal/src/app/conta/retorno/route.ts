// Volta do Keycloak: confere o state, troca o código no servidor e grava a sessão cifrada.
// Qualquer erro leva a /conta?erro=login, sem detalhe técnico na página.
import { NextRequest } from "next/server";

import { identityConfig, identityEnabled } from "@/lib/identity/config";
import { notFoundResponse, redirectTo, refuseMethod } from "@/lib/identity/http";
import { exchangeCode } from "@/lib/identity/oidc";
import { clearFlow, FLOW_COOKIE, readFlow, writeSession } from "@/lib/identity/session";

export const dynamic = "force-dynamic";

export async function GET(request: NextRequest) {
  if (!identityEnabled()) return notFoundResponse();
  const config = identityConfig();
  const flow = await readFlow(config, request.cookies.get(FLOW_COOKIE)?.value);
  const code = request.nextUrl.searchParams.get("code");
  const state = request.nextUrl.searchParams.get("state");

  let response = redirectTo(`${config.portalUrl}/conta?erro=login`);
  if (flow && code && state === flow.state) {
    try {
      const session = await exchangeCode(config, { code, verifier: flow.verifier, nonce: flow.nonce });
      const signedIn = redirectTo(`${config.portalUrl}/conta`);
      await writeSession(config, signedIn, session);
      response = signedIn;
    } catch (error) {
      console.warn("identidade: login não concluído:", error instanceof Error ? error.message : "erro");
    }
  }
  clearFlow(config, response);
  return response;
}

const refuse = refuseMethod("GET");
export { refuse as POST, refuse as PUT, refuse as PATCH, refuse as DELETE, refuse as OPTIONS };
