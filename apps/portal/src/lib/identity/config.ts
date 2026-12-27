// Configuração do login da API externa (ADR-0066, E4c). Lida em tempo de execução, só no
// servidor: nenhuma destas variáveis é NEXT_PUBLIC_, então nada entra no pacote do navegador.

export interface IdentityConfig {
  /** Keycloak visto pelo navegador (ex.: https://api.opendatabrasil.org/auth). */
  keycloakPublicUrl: string;
  /** Keycloak visto pelo servidor do portal (rede interna). */
  keycloakInternalUrl: string;
  /** Serviço api-externa na rede interna. */
  apiUrl: string;
  /** Endereço público do portal: base do redirect e origem aceita nos POSTs. */
  portalUrl: string;
  sessionSecret: string;
  /** Cookies com Secure, exceto em http://127.0.0.1 ou http://localhost. */
  secureCookies: boolean;
}

export const CLIENT_ID = "odb-portal";
export const REALM = "odb";
const MIN_SECRET_BYTES = 32;

export function identityEnabled(): boolean {
  return process.env.ODB_IDENTITY_ENABLED === "true";
}

function required(name: string): string {
  const value = process.env[name]?.trim();
  // A mensagem leva só o nome da variável, nunca o valor.
  if (!value) throw new Error(`identidade ligada sem a variável ${name}`);
  return value.replace(/\/+$/, "");
}

export function identityConfig(): IdentityConfig {
  const portalUrl = required("ODB_PORTAL_PUBLIC_URL");
  const sessionSecret = process.env.ODB_PORTAL_SESSION_SECRET ?? "";
  if (Buffer.byteLength(sessionSecret, "utf8") < MIN_SECRET_BYTES) {
    throw new Error(`ODB_PORTAL_SESSION_SECRET precisa de ${MIN_SECRET_BYTES} bytes ou mais`);
  }
  const { protocol, hostname } = new URL(portalUrl);
  return {
    keycloakPublicUrl: required("ODB_KEYCLOAK_PUBLIC_URL"),
    keycloakInternalUrl: required("ODB_KEYCLOAK_INTERNAL_URL"),
    apiUrl: required("ODB_API_EXTERNA_INTERNAL_URL"),
    portalUrl,
    sessionSecret,
    secureCookies: !(protocol === "http:" && (hostname === "127.0.0.1" || hostname === "localhost")),
  };
}
