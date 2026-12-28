// Revogação de uma chave pelo prefixo.
import { NextRequest } from "next/server";

import { KEY_PREFIX_PATTERN, revokeKey } from "@/lib/identity/apiExterna";
import { accountAction, accountOrNull, errorJson, json, refuseMethod } from "@/lib/identity/http";

export const dynamic = "force-dynamic";

export function POST(request: NextRequest, context: { params: Promise<{ prefix: string }> }) {
  return accountAction(request, async (config, token, body) => {
    const { prefix } = await context.params;
    if (!KEY_PREFIX_PATTERN.test(prefix)) return errorJson("chave_nao_encontrada", 404);
    const reason = body.reason ?? null;
    if (reason !== null && (typeof reason !== "string" || !reason.trim() || reason.length > 200)) {
      return errorJson("pedido_invalido", 400);
    }
    await revokeKey(config, token, prefix, reason);
    return json({ account: await accountOrNull(config, token) });
  });
}

const refuse = refuseMethod("POST");
export { refuse as GET, refuse as PUT, refuse as PATCH, refuse as DELETE, refuse as OPTIONS };
