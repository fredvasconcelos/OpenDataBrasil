// Regras comuns às rotas de /conta: nada em cache, 404 quando a identidade está desligada,
// origem conferida nos POSTs e a ação autenticada (renova a sessão, chama a API e devolve
// a conta atualizada).

import { NextRequest, NextResponse } from "next/server";

import { ApiExternaError, getAccount, type Account } from "./apiExterna";
import { identityConfig, identityEnabled, type IdentityConfig } from "./config";
import {
  clearSession,
  needsRefresh,
  PORTAL_SESSION,
  readSession,
  refreshSession,
  sessionCookie,
  writeSession,
  type Session,
  type SessionKind,
} from "./session";

const NO_STORE = "no-store";
// Corpo das ações: o maior pedido legítimo (motivo de 200 caracteres) fica bem abaixo disto.
export const MAX_ACTION_BYTES = 4 * 1024;
// Nas ações, renova com folga maior que os 30 s: a sessão não pode vencer entre duas ações
// seguidas, com a chave recém-criada ainda na tela.
export const ACTION_REFRESH_MARGIN_MS = 60_000;

export function noStore<T extends Response>(response: T): T {
  response.headers.set("Cache-Control", NO_STORE);
  return response;
}

export const json = (body: unknown, status = 200) => noStore(NextResponse.json(body, { status }));

export const errorJson = (code: string, status: number) => json({ error: { code } }, status);

export const notFoundResponse = () => errorJson("not_found", 404);

export const redirectTo = (url: string, status: 303 | 307 = 307) => noStore(NextResponse.redirect(url, status));

/** Para os métodos que a rota não aceita: 404 desligada, 405 ligada. */
export function refuseMethod(allow: "GET" | "POST", enabled: () => boolean = identityEnabled) {
  return () => {
    if (!enabled()) return notFoundResponse();
    const response = errorJson("method_not_allowed", 405);
    response.headers.set("Allow", allow);
    return response;
  };
}

export const sameOrigin = (config: IdentityConfig, request: NextRequest) =>
  request.headers.get("origin") === new URL(config.portalUrl).origin;

/** Corpo do pedido, só com o tipo esperado e até MAX_ACTION_BYTES. */
export async function readBody(request: NextRequest, contentType: string): Promise<string | null> {
  if (!request.headers.get("content-type")?.toLowerCase().startsWith(contentType)) return null;
  if (!request.body) return null;
  const reader = request.body.getReader();
  const chunks: Uint8Array[] = [];
  let size = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    size += value.byteLength;
    if (size > MAX_ACTION_BYTES) {
      await reader.cancel();
      return null;
    }
    chunks.push(value);
  }
  return Buffer.concat(chunks).toString("utf8");
}

export async function readJson(request: NextRequest): Promise<Record<string, unknown> | null> {
  const text = await readBody(request, "application/json");
  if (text === null) return null;
  try {
    const body: unknown = JSON.parse(text);
    return body && typeof body === "object" && !Array.isArray(body) ? (body as Record<string, unknown>) : null;
  } catch {
    return null;
  }
}

/** Conta atualizada, ou null: a falha da releitura não pode esconder o que a ação já fez. */
export async function accountOrNull(config: IdentityConfig, token: string): Promise<Account | null> {
  try {
    return await getAccount(config, token);
  } catch {
    return null;
  }
}

/** Sessão do pedido, renovada se estiver perto do fim; `renewed` pede a gravação do cookie. */
export async function activeSession(
  config: IdentityConfig,
  request: NextRequest,
  kind: SessionKind = PORTAL_SESSION,
): Promise<{ session: Session | null; renewed: boolean }> {
  const session = await readSession(config, request.cookies.get(sessionCookie(config, kind))?.value, kind);
  if (!session || !needsRefresh(session, ACTION_REFRESH_MARGIN_MS)) return { session, renewed: false };
  return { session: await refreshSession(config, session, kind), renewed: true };
}

export async function accountAction(
  request: NextRequest,
  run: (config: IdentityConfig, token: string, body: Record<string, unknown>) => Promise<NextResponse>,
): Promise<NextResponse> {
  if (!identityEnabled()) return notFoundResponse();
  const config = identityConfig();
  if (!sameOrigin(config, request)) return errorJson("origem_recusada", 403);
  const body = await readJson(request);
  if (!body) return errorJson("pedido_invalido", 400);

  const { session, renewed } = await activeSession(config, request);
  if (!session) {
    const response = errorJson("token_invalido", 401);
    clearSession(config, response);
    return response;
  }

  let response: NextResponse;
  try {
    response = await run(config, session.at, body);
  } catch (error) {
    if (!(error instanceof ApiExternaError)) throw error;
    response = errorJson(error.code, error.status);
  }
  // O refresh token é de uso único: o novo precisa chegar ao navegador mesmo se a ação falhou.
  if (renewed) await writeSession(config, response, session);
  return response;
}
