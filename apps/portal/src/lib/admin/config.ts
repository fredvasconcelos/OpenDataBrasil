// Administração local da API externa (ADR-0066, E4d). Só existe na instância do portal com
// ODB_PORTAL_ADMIN_ENABLED=true; nas demais, tudo em /admin responde 404. Variáveis só do
// servidor, lidas em tempo de execução.
import { loginConfig, type OidcClient } from "@/lib/identity/config";

export const ADMIN_CLIENT: OidcClient = { id: "odb-admin", callbackPath: "/admin/retorno" };
export const ADMIN_ROLE = "odb-admin";
/** acr do token depois do segundo fator (mapa LoA do realm). */
export const ADMIN_ACR = "otp";

export const adminEnabled = () => process.env.ODB_PORTAL_ADMIN_ENABLED === "true";

export const adminConfig = () =>
  loginConfig({
    portalUrl: "ODB_ADMIN_PUBLIC_URL",
    sessionSecret: "ODB_ADMIN_SESSION_SECRET",
    apiUrl: "ODB_ADMIN_API_INTERNAL_URL",
  });
