// Contrato da API de administração (ADR-0066, E4d), escrito à mão a partir do contrato entre
// as unidades: não faz parte do api-schema.ts. As chamadas saem só do servidor.
import type { CreatedKey } from "@/lib/identity/apiExterna";
import type { IdentityConfig } from "@/lib/identity/config";

export interface AdminUser {
  username: string;
  email: string;
  roles: string[];
}

export type AccountStatus = "ativa" | "suspensa";

export interface AdminAccount {
  account_id: string;
  email: string;
  display_name: string;
  plan: string;
  status: AccountStatus;
  created_at: string;
  active_keys: number;
}

export interface AdminKey {
  prefix: string;
  email: string;
  label: string;
  created_at: string;
  expires_at: string;
  revoked_at: string | null;
  revoked_reason: string | null;
  last_used_at: string | null;
}

export interface AuditEvent {
  event_id: string | number;
  at: string;
  actor: string;
  action: string;
  email: string | null;
  prefix: string | null;
  detail: unknown;
}

export interface Plan {
  name: string;
  description: string;
  requests_per_minute: number;
  burst: number;
  requests_per_day: number;
  rows_per_day: number;
}

export interface Plans {
  plans: Plan[];
  global: { requests_per_minute: number; requests_per_day: number; expensive_concurrent: number };
}

export interface UsageDay {
  /** AAAA-MM-DD */
  day: string;
  email: string;
  requests: number;
  rows: number;
}

/** Códigos com texto próprio nas telas (messages: admin.errors). */
export const ADMIN_ERRORS = [
  "login",
  "expirada",
  "token_invalido",
  "sem_permissao",
  "segundo_fator",
  "conta_inexistente",
  "chave_nao_encontrada",
  "conta_existente",
  "plano_invalido",
  "requisicao_invalida",
  "indisponivel",
  "generico",
] as const;

export type AdminErrorKey = (typeof ADMIN_ERRORS)[number];

export const adminErrorKey = (code: string): AdminErrorKey =>
  (ADMIN_ERRORS as readonly string[]).includes(code) ? (code as AdminErrorKey) : "generico";

export const ACCOUNT_ID_PATTERN = /^[A-Za-z0-9_-]{1,64}$/;
export const EMAIL_PATTERN = /^[^\s@]+@[^\s@]+$/;
export const EMAIL_MAX = 254;
export const NAME_MAX = 200;
export const REASON_MAX = 200;
export const AUDIT_LIMITS = [50, 200] as const;
export const USAGE_DAYS = 30;

export type KeyState = "active" | "revoked" | "expired";

export function keyState(key: AdminKey, now = Date.now()): KeyState {
  if (key.revoked_at) return "revoked";
  return new Date(key.expires_at).getTime() <= now ? "expired" : "active";
}

export class AdminApiError extends Error {
  constructor(
    readonly code: string,
    readonly status: number,
  ) {
    super(`api de administração: ${code} (${status})`);
  }
}

const TIMEOUT_MS = 10_000;

async function call(config: IdentityConfig, token: string, path: string, body?: unknown): Promise<Response> {
  let response: Response;
  try {
    response = await fetch(`${config.apiUrl}/api/v1/admin${path}`, {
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
    throw new AdminApiError("indisponivel", 502);
  }
  if (response.ok) return response;
  const error = (await response.json().catch(() => null)) as { error?: { code?: unknown } } | null;
  const code = error?.error?.code;
  throw new AdminApiError(
    typeof code === "string" ? code : response.status === 401 ? "token_invalido" : "generico",
    response.status,
  );
}

const read = async <T>(config: IdentityConfig, token: string, path: string) =>
  (await (await call(config, token, path)).json()) as T;

export const getUser = (config: IdentityConfig, token: string) => read<AdminUser>(config, token, "/sessao");
export const listAccounts = (config: IdentityConfig, token: string) => read<AdminAccount[]>(config, token, "/contas");
export const getPlans = (config: IdentityConfig, token: string) => read<Plans>(config, token, "/planos");
export const listKeys = (config: IdentityConfig, token: string, email: string) =>
  read<AdminKey[]>(config, token, `/chaves?${new URLSearchParams({ email })}`);
export const listAudit = (config: IdentityConfig, token: string, limit: number) =>
  read<AuditEvent[]>(config, token, `/auditoria?limite=${limit}`);
export const listUsage = (config: IdentityConfig, token: string) =>
  read<UsageDay[]>(config, token, `/uso?dias=${USAGE_DAYS}`);

export async function createAccount(config: IdentityConfig, token: string, account: { email: string; display_name: string; plan: string }) {
  await call(config, token, "/contas", account);
}

export async function setStatus(config: IdentityConfig, token: string, change: { email: string; status: AccountStatus; reason: string }) {
  await call(config, token, "/contas/situacao", change);
}

export async function setPlan(config: IdentityConfig, token: string, change: { email: string; plan: string }) {
  await call(config, token, "/contas/plano", change);
}

export async function issueKey(config: IdentityConfig, token: string, request: { email: string; label: string; days: number }): Promise<CreatedKey> {
  const { prefix, key, expires_at } = (await (await call(config, token, "/chaves", request)).json()) as CreatedKey;
  return { prefix, key, expires_at };
}

export async function revokeKey(config: IdentityConfig, token: string, prefix: string, reason: string) {
  await call(config, token, `/chaves/${encodeURIComponent(prefix)}/revogar`, { reason });
}
