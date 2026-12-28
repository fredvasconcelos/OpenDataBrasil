import { NextRequest } from "next/server";

import { REASON_MAX, revokeKey } from "@/lib/admin/api";
import { adminFormAction, field, refuseAdmin } from "@/lib/admin/http";
import { KEY_PREFIX_PATTERN } from "@/lib/identity/apiExterna";

export const dynamic = "force-dynamic";

export function POST(request: NextRequest) {
  return adminFormAction(request, async (config, token, form) => {
    await revokeKey(config, token, field(form, "prefix", 8, KEY_PREFIX_PATTERN), field(form, "reason", REASON_MAX));
    return "chave_revogada";
  });
}

const refuse = refuseAdmin("POST");
export { refuse as GET, refuse as PUT, refuse as PATCH, refuse as DELETE, refuse as OPTIONS };
