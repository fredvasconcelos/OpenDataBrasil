// O cabeçalho pergunta aqui se deve mostrar "Minhas chaves": várias páginas são geradas no
// build, e a identidade é ligada em tempo de execução. Responde sempre 204 (não é página
// vista para as métricas nem ruído de 404 no log) e diz a situação no cabeçalho.
import { identityEnabled } from "@/lib/identity/config";
import { noStore, refuseMethod } from "@/lib/identity/http";

export const IDENTITY_HEADER = "X-ODB-Identidade";

export const dynamic = "force-dynamic";

export function GET() {
  const headers = { [IDENTITY_HEADER]: identityEnabled() ? "on" : "off" };
  return noStore(new Response(null, { status: 204, headers }));
}

const refuse = refuseMethod("GET");
export { refuse as POST, refuse as PUT, refuse as PATCH, refuse as DELETE, refuse as OPTIONS };
