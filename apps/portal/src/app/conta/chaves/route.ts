// Criação de chave. A chave inteira existe só nesta resposta (Cache-Control: no-store): não
// vai para cookie, URL nem log.
import { NextRequest } from "next/server";

import { createKey, DAYS_MAX, LABEL_MAX } from "@/lib/identity/apiExterna";
import { accountAction, accountOrNull, errorJson, json, refuseMethod } from "@/lib/identity/http";

export const dynamic = "force-dynamic";

export function POST(request: NextRequest) {
  return accountAction(request, async (config, token, body) => {
    const label = typeof body.label === "string" ? body.label.trim() : "";
    const days = body.days;
    if (!label || label.length > LABEL_MAX || typeof days !== "number" || !Number.isInteger(days) || days < 1 || days > DAYS_MAX) {
      return errorJson("pedido_invalido", 400);
    }
    const created = await createKey(config, token, label, days);
    return json({ created, account: await accountOrNull(config, token) }, 201);
  });
}

const refuse = refuseMethod("POST");
export { refuse as GET, refuse as PUT, refuse as PATCH, refuse as DELETE, refuse as OPTIONS };
