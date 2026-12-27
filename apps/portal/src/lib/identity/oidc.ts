// OAuth 2.1 com código e PKCE S256 no servidor, contra o realm `odb` do Keycloak. O
// navegador vai à URL pública; troca do código, renovação e saída usam a rede interna.

import { PORTAL_CLIENT, REALM, type IdentityConfig, type OidcClient } from "./config";
import type { Session } from "./session";

const TIMEOUT_MS = 10_000;

/** 32 bytes aleatórios em base64url (43 caracteres): state, nonce e code_verifier. */
export function randomToken(): string {
  return Buffer.from(crypto.getRandomValues(new Uint8Array(32))).toString("base64url");
}

export async function codeChallenge(verifier: string): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier));
  return Buffer.from(digest).toString("base64url");
}

export const redirectUri = (config: IdentityConfig, client: OidcClient = PORTAL_CLIENT) =>
  `${config.portalUrl}${client.callbackPath}`;

/** "registrations" abre o formulário de cadastro do realm, com os mesmos parâmetros do login. */
export type AuthorizationPage = "auth" | "registrations";

const endpoint = (base: string, name: AuthorizationPage | "token" | "logout") =>
  `${base}/realms/${REALM}/protocol/openid-connect/${name}`;

export function authorizationUrl(
  config: IdentityConfig,
  { state, nonce, challenge }: { state: string; nonce: string; challenge: string },
  { client = PORTAL_CLIENT, page = "auth", extra = {} }: { client?: OidcClient; page?: AuthorizationPage; extra?: Record<string, string> } = {},
): string {
  const query = new URLSearchParams({
    ...extra,
    response_type: "code",
    client_id: client.id,
    redirect_uri: redirectUri(config, client),
    scope: "openid email profile",
    code_challenge: challenge,
    code_challenge_method: "S256",
    state,
    nonce,
  });
  return `${endpoint(config.keycloakPublicUrl, page)}?${query}`;
}

function post(url: string, params: Record<string, string>): Promise<Response> {
  return fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded", Accept: "application/json" },
    body: new URLSearchParams(params).toString(),
    cache: "no-store",
    redirect: "error",
    signal: AbortSignal.timeout(TIMEOUT_MS),
  });
}

interface TokenResponse {
  access_token?: unknown;
  refresh_token?: unknown;
  expires_in?: unknown;
  refresh_expires_in?: unknown;
  id_token?: unknown;
}

async function tokens(config: IdentityConfig, client: OidcClient, params: Record<string, string>) {
  const response = await post(endpoint(config.keycloakInternalUrl, "token"), { client_id: client.id, ...params });
  if (!response.ok) throw new Error(`Keycloak recusou o pedido de token (${response.status})`);
  const body = (await response.json()) as TokenResponse;
  const { access_token: at, refresh_token: rt, expires_in: at_s, refresh_expires_in: rt_s } = body;
  if (typeof at !== "string" || typeof rt !== "string" || typeof at_s !== "number" || typeof rt_s !== "number") {
    throw new Error("resposta de token incompleta");
  }
  const now = Date.now();
  const session: Session = { at, rt, atExp: now + at_s * 1000, exp: now + rt_s * 1000 };
  return { session, idToken: typeof body.id_token === "string" ? body.id_token : null };
}

// O id_token chega direto do endpoint de token, pela rede interna (OIDC Core 3.1.3.7):
// aqui só se confere que ele responde a este pedido de login.
function idTokenNonce(idToken: string): unknown {
  try {
    const payload = idToken.split(".")[1] ?? "";
    return (JSON.parse(Buffer.from(payload, "base64url").toString("utf8")) as { nonce?: unknown }).nonce;
  } catch {
    return null;
  }
}

export async function exchangeCode(
  config: IdentityConfig,
  { code, verifier, nonce }: { code: string; verifier: string; nonce: string },
  client: OidcClient = PORTAL_CLIENT,
): Promise<Session> {
  const { session, idToken } = await tokens(config, client, {
    grant_type: "authorization_code",
    code,
    redirect_uri: redirectUri(config, client),
    code_verifier: verifier,
  });
  if (!idToken || idTokenNonce(idToken) !== nonce) throw new Error("nonce do id_token não confere");
  return session;
}

export async function refreshTokens(
  config: IdentityConfig,
  refreshToken: string,
  client: OidcClient = PORTAL_CLIENT,
): Promise<Session> {
  return (await tokens(config, client, { grant_type: "refresh_token", refresh_token: refreshToken })).session;
}

export async function endSession(config: IdentityConfig, refreshToken: string, client: OidcClient = PORTAL_CLIENT): Promise<void> {
  const response = await post(endpoint(config.keycloakInternalUrl, "logout"), {
    client_id: client.id,
    refresh_token: refreshToken,
  });
  if (!response.ok) throw new Error(`Keycloak recusou o fim de sessão (${response.status})`);
}
