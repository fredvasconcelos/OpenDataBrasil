// Início do login da administração: PKCE S256 no servidor, com o pedido de segundo fator.
import { adminConfig, adminEnabled, ADMIN_ACR, ADMIN_CLIENT } from "@/lib/admin/config";
import { adminRedirect, refuseAdmin } from "@/lib/admin/http";
import { ADMIN_SESSION } from "@/lib/admin/session";
import { notFoundResponse } from "@/lib/identity/http";
import { authorizationUrl, codeChallenge, randomToken } from "@/lib/identity/oidc";
import { writeFlow } from "@/lib/identity/session";

export const dynamic = "force-dynamic";

export async function GET() {
  if (!adminEnabled()) return notFoundResponse();
  const config = adminConfig();
  const state = randomToken();
  const nonce = randomToken();
  const verifier = randomToken();
  const url = authorizationUrl(
    config,
    { state, nonce, challenge: await codeChallenge(verifier) },
    { client: ADMIN_CLIENT, extra: { acr_values: ADMIN_ACR } },
  );
  const response = adminRedirect(url);
  await writeFlow(config, response, { state, nonce, verifier }, ADMIN_SESSION);
  return response;
}

const refuse = refuseAdmin("GET");
export { refuse as POST, refuse as PUT, refuse as PATCH, refuse as DELETE, refuse as OPTIONS };
