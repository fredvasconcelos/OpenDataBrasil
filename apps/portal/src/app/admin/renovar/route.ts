// Renovação pedida pelas telas de /admin; volta para a tela de onde veio.
import { NextRequest } from "next/server";

import { adminConfig, adminEnabled } from "@/lib/admin/config";
import { adminRedirect, refuseAdmin } from "@/lib/admin/http";
import { safeReturn } from "@/lib/admin/paths";
import { ADMIN_SESSION } from "@/lib/admin/session";
import { notFoundResponse } from "@/lib/identity/http";
import { clearSession, needsRefresh, readSession, refreshSession, sessionCookie, writeSession } from "@/lib/identity/session";

export const dynamic = "force-dynamic";

export async function GET(request: NextRequest) {
  if (!adminEnabled()) return notFoundResponse();
  const config = adminConfig();
  const back = `${config.portalUrl}${safeReturn(request.nextUrl.searchParams.get("volta"))}`;
  const session = await readSession(config, request.cookies.get(sessionCookie(config, ADMIN_SESSION))?.value, ADMIN_SESSION);
  if (session && !needsRefresh(session)) return adminRedirect(back);
  const renewed = session ? await refreshSession(config, session, ADMIN_SESSION) : null;
  if (!renewed || needsRefresh(renewed)) {
    const response = adminRedirect(`${config.portalUrl}/admin?erro=expirada`);
    clearSession(config, response, ADMIN_SESSION);
    return response;
  }
  const response = adminRedirect(back);
  await writeSession(config, response, renewed, ADMIN_SESSION);
  return response;
}

const refuse = refuseAdmin("GET");
export { refuse as POST, refuse as PUT, refuse as PATCH, refuse as DELETE, refuse as OPTIONS };
