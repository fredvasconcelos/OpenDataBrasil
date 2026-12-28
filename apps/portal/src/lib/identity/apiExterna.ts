// Contrato de conta da api-externa (ADR-0066, E4c), escrito à mão: não faz parte do
// api-schema.ts, que é gerado do OpenAPI do portal. As chamadas saem só do servidor; o
// navegador nunca vê o token.

import type { IdentityConfig } from "./config";

export type KeyState = "active" | "revoked" | "expired";

export interface ApiKey {
  prefix: string;
  label: string;
  created_at: string;
  expires_at: string;
  revoked_at: string | null;
  last_used_at: string | null;
  state: KeyState;
}

export interface Account {
  email: string;
  display_name: string;
  plan: string;
  status: string;
  terms: { required_version: string | null; accepted_version: string | null };
  quotas: { requests_per_minute: number; burst: number; requests_per_day: number; rows_per_day: number };
  usage_today: { requests: number; rows: number };
  keys: ApiKey[];
}

export interface CreatedKey {
  prefix: string;
  /** Chave inteira: existe só nesta resposta. */
  key: string;
  expires_at: string;
}

/** Códigos com texto próprio na página (messages: conta.errors). */
export const ERROR_CODES = [
  "token_invalido",
  "sem_conta",
  "email_nao_verificado",
  "conta_suspensa",
  "conta_vinculada_a_outro",
  "termos_pendentes",
  "limite_de_chaves",
  "chave_nao_encontrada",
] as const;

export type ErrorKey = (typeof ERROR_CODES)[number] | "generico";

export const errorKey = (code: string): ErrorKey =>
  (ERROR_CODES as readonly string[]).includes(code) ? (code as ErrorKey) : "generico";

export const KEY_PREFIX_PATTERN = /^[a-z2-7]{8}$/;
export const LABEL_MAX = 80;
export const DAYS_MAX = 366;

export class ApiExternaError extends Error {
  constructor(
    readonly code: string,
    readonly status: number,
  ) {
    super(`api-externa: ${code} (${status})`);
  }
}

const TIMEOUT_MS = 10_000;

async function call(config: IdentityConfig, token: string, path: string, body?: unknown): Promise<Response> {
  let response: Response;
  try {
    response = await fetch(`${config.apiUrl}/api/v1/conta${path}`, {
      method: body === undefined ? "GET" : "POST",
      headers: {
        Accept: "application/json",
        Authorization: `Bearer ${token}`,
        ...(body === undefined ? {} : { "Content-Type": "application/json" }),
      },
      body: body === undefined ? undefined : JSON.stringify(body),
      cache: "no-store",
      redirect: "error",
      signal: AbortSignal.timeout(TIMEOUT_MS),
    });
  } catch {
    throw new ApiExternaError("indisponivel", 502);
  }
  if (response.ok) return response;
  const error = (await response.json().catch(() => null)) as { error?: { code?: unknown } } | null;
  const code = error?.error?.code;
  throw new ApiExternaError(
    typeof code === "string" ? code : response.status === 401 ? "token_invalido" : "erro",
    response.status,
  );
}

export async function getAccount(config: IdentityConfig, token: string): Promise<Account> {
  return (await (await call(config, token, "")).json()) as Account;
}

export async function acceptTerms(config: IdentityConfig, token: string, version: string): Promise<void> {
  await call(config, token, "/termos", { version });
}

export async function createKey(config: IdentityConfig, token: string, label: string, days: number): Promise<CreatedKey> {
  const { prefix, key, expires_at } = (await (await call(config, token, "/chaves", { label, days })).json()) as CreatedKey;
  return { prefix, key, expires_at };
}

export async function revokeKey(config: IdentityConfig, token: string, prefix: string, reason: string | null): Promise<void> {
  await call(config, token, `/chaves/${encodeURIComponent(prefix)}/revogar`, { reason });
}
