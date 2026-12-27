// Início do login (ADR-0066, E4c): state, nonce e code_verifier ficam num cookie cifrado de
// 10 minutos, e o navegador vai ao Keycloak com o desafio PKCE S256.
import { identityConfig, identityEnabled } from "@/lib/identity/config";
import { notFoundResponse, redirectTo, refuseMethod } from "@/lib/identity/http";
import { authorizationUrl, codeChallenge, randomToken } from "@/lib/identity/oidc";
import { writeFlow } from "@/lib/identity/session";

export const dynamic = "force-dynamic";

export async function GET() {
  if (!identityEnabled()) return notFoundResponse();
  const config = identityConfig();
  const state = randomToken();
  const nonce = randomToken();
  const verifier = randomToken();
  const response = redirectTo(authorizationUrl(config, { state, nonce, challenge: await codeChallenge(verifier) }));
  await writeFlow(config, response, { state, nonce, verifier });
  return response;
}

const refuse = refuseMethod("GET");
export { refuse as POST, refuse as PUT, refuse as PATCH, refuse as DELETE, refuse as OPTIONS };
