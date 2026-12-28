// Emissão de chave para uma conta. A chave inteira existe só nesta resposta (no-store): não
// vai para cookie, URL nem log, por isso esta ação responde JSON e não redireciona.
import { NextRequest } from "next/server";

import { AdminApiError, EMAIL_MAX, EMAIL_PATTERN, issueKey } from "@/lib/admin/api";
import { guardPost, noIndex, refuseAdmin } from "@/lib/admin/http";
import { ADMIN_SESSION } from "@/lib/admin/session";
import { DAYS_MAX, LABEL_MAX } from "@/lib/identity/apiExterna";
import { activeSession, errorJson, json, readJson } from "@/lib/identity/http";
import { clearSession, writeSession } from "@/lib/identity/session";

export const dynamic = "force-dynamic";

export async function POST(request: NextRequest) {
  const guard = guardPost(request);
  if ("refused" in guard) return guard.refused;
  const { config } = guard;
  const body = await readJson(request);
  const email = typeof body?.email === "string" ? body.email.trim() : "";
  const label = typeof body?.label === "string" ? body.label.trim() : "";
  const days = body?.days;
  if (
    !EMAIL_PATTERN.test(email) || email.length > EMAIL_MAX || !label || label.length > LABEL_MAX ||
    typeof days !== "number" || !Number.isInteger(days) || days < 1 || days > DAYS_MAX
  ) {
    return noIndex(errorJson("requisicao_invalida", 400));
  }

  const { session, renewed } = await activeSession(config, request, ADMIN_SESSION);
  if (!session) {
    const response = noIndex(errorJson("token_invalido", 401));
    clearSession(config, response, ADMIN_SESSION);
    return response;
  }
  let response;
  try {
    response = json({ created: await issueKey(config, session.at, { email, label, days }) }, 201);
  } catch (error) {
    if (!(error instanceof AdminApiError)) throw error;
    response = errorJson(error.code, error.status);
  }
  if (renewed) await writeSession(config, response, session, ADMIN_SESSION);
  return noIndex(response);
}

const refuse = refuseAdmin("POST");
export { refuse as GET, refuse as PUT, refuse as PATCH, refuse as DELETE, refuse as OPTIONS };
