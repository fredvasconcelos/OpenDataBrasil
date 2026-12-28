// Sessão da administração: separada da de /conta (cookie, segredo e finalidade HKDF
// próprios) e só aberta, ou renovada, com segundo fator e o papel odb-admin.
import type { Session, SessionKind } from "@/lib/identity/session";

import { ADMIN_ACR, ADMIN_CLIENT, ADMIN_ROLE } from "./config";

export type AccessRefusal = "segundo_fator" | "sem_permissao";

export class AdminAccessError extends Error {
  constructor(readonly code: AccessRefusal) {
    super(`login de administração recusado: ${code}`);
  }
}

// O access token chega direto do endpoint de token, pela rede interna: aqui só se leem as
// claims. A assinatura e a validade são conferidas pela API, por introspecção, a cada pedido.
function claims(token: string): { acr?: unknown; realm_access?: { roles?: unknown } } {
  try {
    const value: unknown = JSON.parse(Buffer.from(token.split(".")[1] ?? "", "base64url").toString("utf8"));
    return value && typeof value === "object" ? value : {};
  } catch {
    return {};
  }
}

export function assertAdmin(session: Session): void {
  const { acr, realm_access } = claims(session.at);
  if (acr !== ADMIN_ACR) throw new AdminAccessError("segundo_fator");
  const roles = realm_access?.roles;
  if (!Array.isArray(roles) || !roles.includes(ADMIN_ROLE)) throw new AdminAccessError("sem_permissao");
}

export const ADMIN_SESSION: SessionKind = {
  client: ADMIN_CLIENT,
  sessionName: "odb_admin_sessao",
  flowName: "odb_admin_fluxo",
  flowPath: "/admin",
  // Cookies de 127.0.0.1 valem para todas as portas: o caminho evita mandá-lo ao portal público.
  localPath: "/admin",
  sessionPurpose: "admin-sessao",
  flowPurpose: "admin-fluxo",
  accept: assertAdmin,
};
