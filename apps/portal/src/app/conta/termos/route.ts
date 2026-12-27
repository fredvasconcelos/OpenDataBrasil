// Aceite dos termos: repassa a versão à api-externa e devolve a conta atualizada.
import { NextRequest } from "next/server";

import { acceptTerms } from "@/lib/identity/apiExterna";
import { accountAction, accountOrNull, errorJson, json, refuseMethod } from "@/lib/identity/http";

export const dynamic = "force-dynamic";

export function POST(request: NextRequest) {
  return accountAction(request, async (config, token, body) => {
    const { version } = body;
    if (typeof version !== "string" || !version || version.length > 64) return errorJson("pedido_invalido", 400);
    await acceptTerms(config, token, version);
    return json({ account: await accountOrNull(config, token) });
  });
}

const refuse = refuseMethod("POST");
export { refuse as GET, refuse as PUT, refuse as PATCH, refuse as DELETE, refuse as OPTIONS };
