import { NextRequest } from "next/server";

import { EMAIL_MAX, EMAIL_PATTERN, NAME_MAX, setPlan } from "@/lib/admin/api";
import { adminFormAction, field, refuseAdmin } from "@/lib/admin/http";

export const dynamic = "force-dynamic";

export function POST(request: NextRequest) {
  return adminFormAction(request, async (config, token, form) => {
    await setPlan(config, token, {
      email: field(form, "email", EMAIL_MAX, EMAIL_PATTERN),
      plan: field(form, "plan", NAME_MAX),
    });
    return "plano_alterado";
  });
}

const refuse = refuseAdmin("POST");
export { refuse as GET, refuse as PUT, refuse as PATCH, refuse as DELETE, refuse as OPTIONS };
