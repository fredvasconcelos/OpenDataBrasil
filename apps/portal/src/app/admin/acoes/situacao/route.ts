import { NextRequest } from "next/server";

import { EMAIL_MAX, EMAIL_PATTERN, REASON_MAX, setStatus } from "@/lib/admin/api";
import { adminFormAction, field, refuseAdmin } from "@/lib/admin/http";

export const dynamic = "force-dynamic";

export function POST(request: NextRequest) {
  return adminFormAction(request, async (config, token, form) => {
    await setStatus(config, token, {
      email: field(form, "email", EMAIL_MAX, EMAIL_PATTERN),
      status: field(form, "status", 8, /^(ativa|suspensa)$/) as "ativa" | "suspensa",
      reason: field(form, "reason", REASON_MAX),
    });
    return "situacao_alterada";
  });
}

const refuse = refuseAdmin("POST");
export { refuse as GET, refuse as PUT, refuse as PATCH, refuse as DELETE, refuse as OPTIONS };
