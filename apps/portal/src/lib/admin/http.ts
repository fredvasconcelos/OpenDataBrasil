// Regras das rotas de /admin: 404 com a administração desligada, origem conferida nos POSTs,
// noindex e sem cache. As ações vêm de formulários comuns e voltam à tela com um aviso ou um
// código de erro; nada além disso vai para a URL.
import { NextRequest, NextResponse } from "next/server";

import type { IdentityConfig } from "@/lib/identity/config";
import { activeSession, errorJson, notFoundResponse, readBody, redirectTo, refuseMethod, sameOrigin } from "@/lib/identity/http";
import { clearSession, writeSession } from "@/lib/identity/session";

import { AdminApiError, adminErrorKey } from "./api";
import { adminConfig, adminEnabled } from "./config";
import { safeReturn } from "./paths";
import { ADMIN_SESSION } from "./session";

export const NOINDEX = "noindex, nofollow";

export function noIndex<T extends Response>(response: T): T {
  response.headers.set("X-Robots-Tag", NOINDEX);
  return response;
}

export const adminRedirect = (url: string, status: 303 | 307 = 307) => noIndex(redirectTo(url, status));

export const refuseAdmin = (allow: "GET" | "POST") => refuseMethod(allow, adminEnabled);

/** Recusas comuns a qualquer POST: administração desligada ou origem diferente da dela. */
export function guardPost(request: NextRequest): { config: IdentityConfig } | { refused: NextResponse } {
  if (!adminEnabled()) return { refused: notFoundResponse() };
  const config = adminConfig();
  if (!sameOrigin(config, request)) return { refused: noIndex(errorJson("origem_recusada", 403)) };
  return { config };
}

export type Notice = "conta_criada" | "situacao_alterada" | "plano_alterado" | "chave_revogada";
export const NOTICES: readonly string[] = ["conta_criada", "situacao_alterada", "plano_alterado", "chave_revogada"];

export async function adminFormAction(
  request: NextRequest,
  run: (config: IdentityConfig, token: string, form: URLSearchParams) => Promise<Notice>,
): Promise<NextResponse> {
  const guard = guardPost(request);
  if ("refused" in guard) return guard.refused;
  const { config } = guard;
  const body = await readBody(request, "application/x-www-form-urlencoded");
  if (body === null) return noIndex(errorJson("pedido_invalido", 400));
  const form = new URLSearchParams(body);
  const back = new URL(`${config.portalUrl}${safeReturn(form.get("volta"))}`);

  const { session, renewed } = await activeSession(config, request, ADMIN_SESSION);
  if (!session) {
    back.searchParams.set("erro", "expirada");
    const response = adminRedirect(back.href, 303);
    clearSession(config, response, ADMIN_SESSION);
    return response;
  }
  try {
    back.searchParams.set("aviso", await run(config, session.at, form));
  } catch (error) {
    if (!(error instanceof AdminApiError)) throw error;
    back.searchParams.set("erro", adminErrorKey(error.code));
  }
  const response = adminRedirect(back.href, 303);
  // O refresh token é de uso único: o novo precisa chegar ao navegador mesmo se a ação falhou.
  if (renewed) await writeSession(config, response, session, ADMIN_SESSION);
  return response;
}

/** Campo obrigatório do formulário, aparado e dentro do limite; fora disso, recusa o pedido. */
export function field(form: URLSearchParams, name: string, max: number, pattern?: RegExp): string {
  const value = form.get(name)?.trim() ?? "";
  if (!value || value.length > max || (pattern && !pattern.test(value))) {
    throw new AdminApiError("requisicao_invalida", 422);
  }
  return value;
}
