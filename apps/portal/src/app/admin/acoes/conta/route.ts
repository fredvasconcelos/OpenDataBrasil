import { NextRequest } from "next/server";

import { createAccount, EMAIL_MAX, EMAIL_PATTERN, NAME_MAX } from "@/lib/admin/api";
import { adminFormAction, field, refuseAdmin } from "@/lib/admin/http";

export const dynamic = "force-dynamic";

export function POST(request: NextRequest) {
  return adminFormAction(request, async (config, token, form) => {
    await createAccount(config, token, {
      email: field(form, "email", EMAIL_MAX, EMAIL_PATTERN),
      display_name: field(form, "display_name", NAME_MAX),
      plan: field(form, "plan", NAME_MAX),
    });
    return "conta_criada";
  });
}

const refuse = refuseAdmin("POST");
export { refuse as GET, refuse as PUT, refuse as PATCH, refuse as DELETE, refuse as OPTIONS };
