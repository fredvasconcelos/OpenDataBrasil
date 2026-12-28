// Sessão do portal: os tokens do Keycloak ficam só num cookie httpOnly cifrado. O navegador
// nunca os lê.

import type { NextResponse } from "next/server";

import { PORTAL_CLIENT, type IdentityConfig, type OidcClient } from "./config";
import { refreshTokens } from "./oidc";
import { seal, unseal, type Purpose } from "./seal";

export const SESSION_COOKIE = "odb_sessao";
export const FLOW_COOKIE = "odb_fluxo";
export const FLOW_SECONDS = 600;
/** Renova quando o access token vence em menos disto. */
export const REFRESH_MARGIN_MS = 30_000;
// Navegadores descartam em silêncio cookies acima de 4096 bytes (nome e atributos inclusos).
const MAX_COOKIE_VALUE = 3900;

/** O que separa um login do outro: cliente, cookies e finalidades das chaves de cifra. */
export interface SessionKind {
  client: OidcClient;
  sessionName: string;
  flowName: string;
  flowPath: string;
  /** Path do cookie de sessão sem Secure; com Secure, o prefixo __Host- exige "/". */
  localPath: string;
  sessionPurpose: Purpose;
  flowPurpose: Purpose;
  /** Lança erro se a sessão, nova ou renovada, não cumpre as exigências deste login. */
  accept?: (session: Session) => void;
}

export const PORTAL_SESSION: SessionKind = {
  client: PORTAL_CLIENT,
  sessionName: SESSION_COOKIE,
  flowName: FLOW_COOKIE,
  flowPath: "/conta",
  localPath: "/",
  sessionPurpose: "sessao",
  flowPurpose: "fluxo",
};

// Com Secure, o prefixo __Host- obriga Path=/ e proíbe Domain: um subdomínio não consegue
// plantar uma sessão de outra conta neste cookie.
export const sessionCookie = (config: IdentityConfig, kind: SessionKind = PORTAL_SESSION) =>
  config.secureCookies ? `__Host-${kind.sessionName}` : kind.sessionName;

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

export const readSession = (config: IdentityConfig, value: string | undefined, kind: SessionKind = PORTAL_SESSION) =>
  unseal<Session>(value, kind.sessionPurpose, config.sessionSecret);

export const readFlow = (config: IdentityConfig, value: string | undefined, kind: SessionKind = PORTAL_SESSION) =>
  unseal<Flow>(value, kind.flowPurpose, config.sessionSecret);

function options(config: IdentityConfig, path: string) {
  return { httpOnly: true, secure: config.secureCookies, sameSite: "lax" as const, path };
}

const sessionOptions = (config: IdentityConfig, kind: SessionKind) =>
  options(config, config.secureCookies ? "/" : kind.localPath);

export async function writeSession(
  config: IdentityConfig,
  response: NextResponse,
  session: Session,
  kind: SessionKind = PORTAL_SESSION,
): Promise<void> {
  const value = await seal(session, kind.sessionPurpose, config.sessionSecret);
  if (value.length > MAX_COOKIE_VALUE) throw new Error(`cookie de sessão grande demais (${value.length} bytes)`);
  const maxAge = Math.max(0, Math.floor((session.exp - Date.now()) / 1000));
  response.cookies.set(sessionCookie(config, kind), value, { ...sessionOptions(config, kind), maxAge });
}

export function clearSession(config: IdentityConfig, response: NextResponse, kind: SessionKind = PORTAL_SESSION): void {
  response.cookies.set(sessionCookie(config, kind), "", { ...sessionOptions(config, kind), maxAge: 0 });
}

export async function writeFlow(
  config: IdentityConfig,
  response: NextResponse,
  flow: Omit<Flow, "exp">,
  kind: SessionKind = PORTAL_SESSION,
): Promise<void> {
  const value = await seal<Flow>({ ...flow, exp: Date.now() + FLOW_SECONDS * 1000 }, kind.flowPurpose, config.sessionSecret);
  response.cookies.set(kind.flowName, value, { ...options(config, kind.flowPath), maxAge: FLOW_SECONDS });
}

export function clearFlow(config: IdentityConfig, response: NextResponse, kind: SessionKind = PORTAL_SESSION): void {
  response.cookies.set(kind.flowName, "", { ...options(config, kind.flowPath), maxAge: 0 });
}

// O realm usa refresh token de uso único (revokeRefreshToken, sem reuso): duas renovações
// com o mesmo token derrubariam a sessão. Pedidos simultâneos (duas abas) ou que chegam
// antes de o navegador gravar o cookie novo compartilham o mesmo resultado por alguns
// segundos. Vale por processo; o portal roda em um só.
const REUSE_MS = 10_000;
const inFlight = new Map<string, Promise<Session | null>>();

/** Sessão renovada, ou null se o Keycloak recusou ou não respondeu: pede-se novo login. */
export function refreshSession(
  config: IdentityConfig,
  session: Session,
  kind: SessionKind = PORTAL_SESSION,
): Promise<Session | null> {
  const pending = inFlight.get(session.rt);
  if (pending) return pending;
  const result = refreshTokens(config, session.rt, kind.client)
    .then((renewed) => {
      kind.accept?.(renewed);
      return renewed;
    })
    .catch((error: unknown) => {
      console.warn("identidade: renovação da sessão falhou:", error instanceof Error ? error.message : "erro");
      return null;
    });
  inFlight.set(session.rt, result);
  void result.finally(() => setTimeout(() => inFlight.delete(session.rt), REUSE_MS).unref?.());
  return result;
}
