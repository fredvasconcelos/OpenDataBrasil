// Sessão do portal: os tokens do Keycloak ficam só num cookie httpOnly cifrado. O navegador
// nunca os lê.

import type { NextResponse } from "next/server";

import type { IdentityConfig } from "./config";
import { refreshTokens } from "./oidc";
import { seal, unseal } from "./seal";

export const SESSION_COOKIE = "odb_sessao";
// Com Secure, o prefixo __Host- obriga Path=/ e proíbe Domain: um subdomínio não consegue
// plantar uma sessão de outra conta neste cookie.
export const sessionCookie = (config: IdentityConfig) =>
  config.secureCookies ? `__Host-${SESSION_COOKIE}` : SESSION_COOKIE;
export const FLOW_COOKIE = "odb_fluxo";
export const FLOW_SECONDS = 600;
/** Renova quando o access token vence em menos disto. */
export const REFRESH_MARGIN_MS = 30_000;
// Navegadores descartam em silêncio cookies acima de 4096 bytes (nome e atributos inclusos).
const MAX_COOKIE_VALUE = 3900;

export interface Session {
  /** access token */
  at: string;
  /** refresh token */
  rt: string;
  atExp: number;
  /** vencimento do refresh token, e da própria sessão */
  exp: number;
}

export interface Flow {
  state: string;
  nonce: string;
  verifier: string;
  exp: number;
}

export const needsRefresh = (session: Session, marginMs = REFRESH_MARGIN_MS) => session.atExp - Date.now() < marginMs;

export const readSession = (config: IdentityConfig, value: string | undefined) =>
  unseal<Session>(value, "sessao", config.sessionSecret);

export const readFlow = (config: IdentityConfig, value: string | undefined) =>
  unseal<Flow>(value, "fluxo", config.sessionSecret);

function options(config: IdentityConfig, path: "/" | "/conta") {
  return { httpOnly: true, secure: config.secureCookies, sameSite: "lax" as const, path };
}

export async function writeSession(config: IdentityConfig, response: NextResponse, session: Session): Promise<void> {
  const value = await seal(session, "sessao", config.sessionSecret);
  if (value.length > MAX_COOKIE_VALUE) throw new Error(`cookie de sessão grande demais (${value.length} bytes)`);
  const maxAge = Math.max(0, Math.floor((session.exp - Date.now()) / 1000));
  response.cookies.set(sessionCookie(config), value, { ...options(config, "/"), maxAge });
}

export function clearSession(config: IdentityConfig, response: NextResponse): void {
  response.cookies.set(sessionCookie(config), "", { ...options(config, "/"), maxAge: 0 });
}

export async function writeFlow(config: IdentityConfig, response: NextResponse, flow: Omit<Flow, "exp">): Promise<void> {
  const value = await seal<Flow>({ ...flow, exp: Date.now() + FLOW_SECONDS * 1000 }, "fluxo", config.sessionSecret);
  response.cookies.set(FLOW_COOKIE, value, { ...options(config, "/conta"), maxAge: FLOW_SECONDS });
}

export function clearFlow(config: IdentityConfig, response: NextResponse): void {
  response.cookies.set(FLOW_COOKIE, "", { ...options(config, "/conta"), maxAge: 0 });
}

// O realm usa refresh token de uso único (revokeRefreshToken, sem reuso): duas renovações
// com o mesmo token derrubariam a sessão. Pedidos simultâneos (duas abas) ou que chegam
// antes de o navegador gravar o cookie novo compartilham o mesmo resultado por alguns
// segundos. Vale por processo; o portal roda em um só.
const REUSE_MS = 10_000;
const inFlight = new Map<string, Promise<Session | null>>();

/** Sessão renovada, ou null se o Keycloak recusou ou não respondeu: pede-se novo login. */
export function refreshSession(config: IdentityConfig, session: Session): Promise<Session | null> {
  const pending = inFlight.get(session.rt);
  if (pending) return pending;
  const result = refreshTokens(config, session.rt).catch((error: unknown) => {
    console.warn("identidade: renovação da sessão falhou:", error instanceof Error ? error.message : "erro");
    return null;
  });
  inFlight.set(session.rt, result);
  void result.finally(() => setTimeout(() => inFlight.delete(session.rt), REUSE_MS).unref?.());
  return result;
}
