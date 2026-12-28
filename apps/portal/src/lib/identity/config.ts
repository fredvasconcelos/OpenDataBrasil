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

/** Cliente OpenID do realm e o caminho do portal para onde o Keycloak devolve o código. */
export interface OidcClient {
  id: string;
  callbackPath: string;
}

export const PORTAL_CLIENT: OidcClient = { id: "odb-portal", callbackPath: "/conta/retorno" };
export const REALM = "odb";
const MIN_SECRET_BYTES = 32;

export function identityEnabled(): boolean {
  return process.env.ODB_IDENTITY_ENABLED === "true";
}

export function requiredEnv(name: string): string {
  const value = process.env[name]?.trim();
  // A mensagem leva só o nome da variável, nunca o valor.
  if (!value) throw new Error(`identidade ligada sem a variável ${name}`);
  return value.replace(/\/+$/, "");
}

/** Configuração de um login; cada área do portal tem o próprio endereço, segredo e API. */
export function loginConfig(names: { portalUrl: string; sessionSecret: string; apiUrl: string }): IdentityConfig {
  const portalUrl = requiredEnv(names.portalUrl);
  const sessionSecret = process.env[names.sessionSecret] ?? "";
  if (Buffer.byteLength(sessionSecret, "utf8") < MIN_SECRET_BYTES) {
    throw new Error(`${names.sessionSecret} precisa de ${MIN_SECRET_BYTES} bytes ou mais`);
  }
  const { protocol, hostname } = new URL(portalUrl);
  return {
    keycloakPublicUrl: requiredEnv("ODB_KEYCLOAK_PUBLIC_URL"),
    keycloakInternalUrl: requiredEnv("ODB_KEYCLOAK_INTERNAL_URL"),
    apiUrl: requiredEnv(names.apiUrl),
    portalUrl,
    sessionSecret,
    secureCookies: !(protocol === "http:" && (hostname === "127.0.0.1" || hostname === "localhost")),
  };
}

export const identityConfig = () =>
  loginConfig({
    portalUrl: "ODB_PORTAL_PUBLIC_URL",
    sessionSecret: "ODB_PORTAL_SESSION_SECRET",
    apiUrl: "ODB_API_EXTERNA_INTERNAL_URL",
  });
