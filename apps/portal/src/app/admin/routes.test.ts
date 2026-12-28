// @vitest-environment node
import { NextRequest, type NextResponse } from "next/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { adminConfig } from "@/lib/admin/config";
import { safeReturn } from "@/lib/admin/paths";
import { ADMIN_SESSION } from "@/lib/admin/session";
import { seal } from "@/lib/identity/seal";
import { readSession, type Session } from "@/lib/identity/session";

import * as createAccount from "./acoes/conta/route";
import * as plan from "./acoes/plano/route";
import * as revoke from "./acoes/revogar/route";
import * as status from "./acoes/situacao/route";
import * as keys from "./chaves/route";
import * as start from "./entrar/route";
import * as renew from "./renovar/route";
import * as callback from "./retorno/route";
import * as signOut from "./sair/route";

const PORTAL = "http://127.0.0.1:3002";
const SECRET = "admin-".repeat(6);
const PORTAL_SECRET = "teste-".repeat(6);

beforeEach(() => {
  vi.stubEnv("ODB_PORTAL_ADMIN_ENABLED", "true");
  vi.stubEnv("ODB_KEYCLOAK_PUBLIC_URL", "https://api.exemplo/auth");
  vi.stubEnv("ODB_KEYCLOAK_INTERNAL_URL", "http://keycloak:8080/auth");
  vi.stubEnv("ODB_ADMIN_API_INTERNAL_URL", "http://access-admin-api:8000");
  vi.stubEnv("ODB_ADMIN_PUBLIC_URL", PORTAL);
  vi.stubEnv("ODB_ADMIN_SESSION_SECRET", SECRET);
  vi.spyOn(console, "warn").mockImplementation(() => {});
});
afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const stubFetch = (...responses: Response[]) => {
  const fetch = vi.fn<(url: string, init: RequestInit) => Promise<Response>>();
  for (const response of responses) fetch.mockResolvedValueOnce(response);
  vi.stubGlobal("fetch", fetch);
  return fetch;
};

const request = (path: string, init: { method?: string; cookie?: Record<string, string>; headers?: Record<string, string>; body?: string } = {}) => {
  const headers = new Headers(init.headers);
  if (init.cookie) headers.set("cookie", Object.entries(init.cookie).map(([k, v]) => `${k}=${v}`).join("; "));
  return new NextRequest(`${PORTAL}${path}`, { method: init.method ?? "GET", headers, body: init.body });
};

const jwt = (claims: unknown) => `h.${Buffer.from(JSON.stringify(claims)).toString("base64url")}.s`;
const ADMIN_TOKEN = jwt({ acr: "otp", realm_access: { roles: ["odb-admin"] } });

let serial = 0;
const session = (patch: Partial<Session> = {}): Session => {
  serial += 1;
  return { at: ADMIN_TOKEN, rt: `r-admin-${serial}`, atExp: Date.now() + 300_000, exp: Date.now() + 1_800_000, ...patch };
};
const cookie = async (patch: Partial<Session> = {}) => ({
  [ADMIN_SESSION.sessionName]: await seal(session(patch), "admin-sessao", SECRET),
});

const form = async (path: string, fields: Record<string, string>, { origin = PORTAL, patch = {} as Partial<Session> } = {}) =>
  request(path, {
    method: "POST",
    cookie: await cookie(patch),
    headers: { origin, "content-type": "application/x-www-form-urlencoded" },
    body: new URLSearchParams(fields).toString(),
  });

const json = async (body: unknown, origin = PORTAL, patch: Partial<Session> = {}) =>
  request("/admin/chaves", {
    method: "POST",
    cookie: await cookie(patch),
    headers: { origin, "content-type": "application/json" },
    body: JSON.stringify(body),
  });

const tokens = (at: string, extra: Record<string, unknown> = {}) =>
  Response.json({ access_token: at, refresh_token: "r-novo", expires_in: 300, refresh_expires_in: 1800, ...extra });
const idToken = (nonce: string) => jwt({ nonce });
const sessionValue = (response: Response) => (response as NextResponse).cookies.get(ADMIN_SESSION.sessionName);

async function startLogin() {
  const response = await start.GET();
  const url = new URL(response.headers.get("location")!);
  const flow = { [ADMIN_SESSION.flowName]: (response as NextResponse).cookies.get(ADMIN_SESSION.flowName)!.value };
  return { response, url, flow };
}

const ACTIONS = { createAccount, status, plan, revoke, keys, signOut };
const ALL = { ...ACTIONS, start, callback, renew };

describe("administração desligada", () => {
  it("responde 404 em todas as rotas e métodos, sem chamar nada", async () => {
    for (const value of [undefined, "false", "1"]) {
      vi.stubEnv("ODB_PORTAL_ADMIN_ENABLED", value);
      const fetch = stubFetch();
      for (const [name, route] of Object.entries(ALL)) {
        for (const method of ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"] as const) {
          const handler = (route as unknown as Record<string, (r: NextRequest) => Response | Promise<Response>>)[method];
          const response = await handler!(request("/admin", { method, headers: { origin: PORTAL } }));
          expect(response.status, `${name} ${method}`).toBe(404);
          expect(response.headers.get("cache-control")).toBe("no-store");
          expect(response.headers.get("set-cookie")).toBeNull();
        }
      }
      expect(fetch).not.toHaveBeenCalled();
    }
  });

  it("ligada, método errado é 405", () => {
    const refused = (keys as unknown as { GET: () => Response }).GET();
    expect(refused.status).toBe(405);
    expect(refused.headers.get("allow")).toBe("POST");
  });
});

describe("entrada", () => {
  it("vai ao Keycloak com o cliente odb-admin, PKCE S256 e pedido de segundo fator", async () => {
    const { response, url, flow } = await startLogin();
    expect(url.origin + url.pathname).toBe("https://api.exemplo/auth/realms/odb/protocol/openid-connect/auth");
    expect(Object.fromEntries(url.searchParams)).toMatchObject({
      client_id: "odb-admin",
      redirect_uri: `${PORTAL}/admin/retorno`,
      code_challenge_method: "S256",
      acr_values: "otp",
    });
    expect(response.headers.get("cache-control")).toBe("no-store");
    expect(response.headers.get("x-robots-tag")).toBe("noindex, nofollow");
    expect((response as NextResponse).cookies.get(ADMIN_SESSION.flowName)).toMatchObject({ httpOnly: true, path: "/admin", maxAge: 600 });
    expect(Object.keys(flow)).toEqual(["odb_admin_fluxo"]);
  });

  it("abre a sessão com otp e o papel, num cookie próprio", async () => {
    const { url, flow } = await startLogin();
    const fetch = stubFetch(tokens(ADMIN_TOKEN, { id_token: idToken(url.searchParams.get("nonce")!) }));
    const response = await callback.GET(request(`/admin/retorno?code=c1&state=${url.searchParams.get("state")}`, { cookie: flow }));
    expect(response.headers.get("location")).toBe(`${PORTAL}/admin`);
    expect(new URLSearchParams(String(fetch.mock.calls[0]![1].body)).get("client_id")).toBe("odb-admin");
    const value = sessionValue(response)!;
    expect(value).toMatchObject({ httpOnly: true, sameSite: "lax", path: "/admin" });
    expect(await readSession(adminConfig(), value.value, ADMIN_SESSION)).toMatchObject({ at: ADMIN_TOKEN });
  });

  it.each([
    ["segundo_fator", { acr: "senha", realm_access: { roles: ["odb-admin"] } }],
    ["segundo_fator", { realm_access: { roles: ["odb-admin"] } }],
    ["segundo_fator", { acr: "1", realm_access: { roles: ["odb-admin"] } }],
    ["sem_permissao", { acr: "otp", realm_access: { roles: ["odb"] } }],
    ["sem_permissao", { acr: "otp" }],
  ])("recusa com %s, não grava sessão e encerra o login no Keycloak", async (code, claims) => {
    const { url, flow } = await startLogin();
    const fetch = stubFetch(tokens(jwt(claims), { id_token: idToken(url.searchParams.get("nonce")!) }), new Response(null, { status: 204 }));
    const response = await callback.GET(request(`/admin/retorno?code=c1&state=${url.searchParams.get("state")}`, { cookie: flow }));
    expect(response.headers.get("location")).toBe(`${PORTAL}/admin?erro=${code}`);
    expect(sessionValue(response)).toMatchObject({ value: "", maxAge: 0 });
    expect(fetch.mock.calls[1]![0]).toBe("http://keycloak:8080/auth/realms/odb/protocol/openid-connect/logout");
    expect(new URLSearchParams(String(fetch.mock.calls[1]![1].body)).get("client_id")).toBe("odb-admin");
  });

  it("recusa state divergente ou o cookie de fluxo do /conta, sem falar com o Keycloak", async () => {
    const fetch = stubFetch();
    const alheio = await seal({ state: "s", nonce: "n", verifier: "v", exp: Date.now() + 60_000 }, "fluxo", SECRET);
    for (const flow of [undefined, { [ADMIN_SESSION.flowName]: alheio }, { odb_fluxo: alheio }]) {
      const response = await callback.GET(request("/admin/retorno?code=c1&state=s", { cookie: flow }));
      expect(response.headers.get("location")).toBe(`${PORTAL}/admin?erro=login`);
    }
    expect(fetch).not.toHaveBeenCalled();
  });
});

describe("sessão separada da de /conta", () => {
  it("nenhum cookie do /conta abre /admin, mesmo com o mesmo segredo", async () => {
    vi.stubEnv("ODB_ADMIN_SESSION_SECRET", PORTAL_SECRET);
    const contaValue = await seal(session(), "sessao", PORTAL_SECRET);
    const fetch = stubFetch();
    for (const name of ["odb_sessao", "__Host-odb_sessao", ADMIN_SESSION.sessionName]) {
      const response = await status.POST(
        request("/admin/acoes/situacao", {
          method: "POST",
          cookie: { [name]: contaValue },
          headers: { origin: PORTAL, "content-type": "application/x-www-form-urlencoded" },
          body: "email=a%40b.org&status=suspensa&reason=x",
        }),
      );
      expect(response.headers.get("location")).toBe(`${PORTAL}/admin?erro=expirada`);
    }
    expect(fetch).not.toHaveBeenCalled();
  });

  it("em HTTPS usa o prefixo __Host- com Path=/", async () => {
    vi.stubEnv("ODB_ADMIN_PUBLIC_URL", "https://admin.exemplo");
    const { url, flow } = await startLogin();
    stubFetch(tokens(ADMIN_TOKEN, { id_token: idToken(url.searchParams.get("nonce")!) }));
    const response = await callback.GET(request(`/admin/retorno?code=c1&state=${url.searchParams.get("state")}`, { cookie: flow }));
    expect((response as NextResponse).cookies.get("__Host-odb_admin_sessao")).toMatchObject({ secure: true, path: "/" });
  });
});

describe("origem", () => {
  it("toda ação de outra origem é recusada, sem chamar Keycloak nem API", async () => {
    const fetch = stubFetch();
    for (const origin of ["https://alheio.exemplo", "null", "http://127.0.0.1:3000", `${PORTAL}.alheio`]) {
      for (const [name, route] of Object.entries(ACTIONS)) {
        const response = await route.POST(await form("/admin/x", { email: "a@b.org" }, { origin }));
        expect(response.status, `${name} ${origin}`).toBe(403);
        expect(response.headers.get("set-cookie")).toBeNull();
      }
    }
    expect(fetch).not.toHaveBeenCalled();
  });
});

describe("ações", () => {
  const cases = [
    [createAccount, { email: "a@b.org", display_name: " Ana ", plan: "piloto" }, "/contas", { email: "a@b.org", display_name: "Ana", plan: "piloto" }, "conta_criada"],
    [status, { email: "a@b.org", status: "suspensa", reason: "abuso" }, "/contas/situacao", { email: "a@b.org", status: "suspensa", reason: "abuso" }, "situacao_alterada"],
    [plan, { email: "a@b.org", plan: "padrao" }, "/contas/plano", { email: "a@b.org", plan: "padrao" }, "plano_alterado"],
    [revoke, { prefix: "abcdefgh", reason: "vazou" }, "/chaves/abcdefgh/revogar", { reason: "vazou" }, "chave_revogada"],
  ] as const;

  it.each(cases)("chama o contrato exato e volta à tela com o aviso (%#)", async (route, fields, path, body, notice) => {
    const fetch = stubFetch(new Response(null, { status: 204 }));
    const response = await route.POST(await form("/admin/x", { ...fields, volta: "/admin/contas/abc-1" }));
    expect(response.status).toBe(303);
    expect(response.headers.get("location")).toBe(`${PORTAL}/admin/contas/abc-1?aviso=${notice}`);
    expect(response.headers.get("cache-control")).toBe("no-store");
    const [target, init] = fetch.mock.calls[0]!;
    expect(target).toBe(`http://access-admin-api:8000/api/v1/admin${path}`);
    expect(init.method).toBe("POST");
    expect(new Headers(init.headers).get("authorization")).toBe(`Bearer ${ADMIN_TOKEN}`);
    expect(JSON.parse(String(init.body))).toEqual(body);
  });

  it("leva o código de erro da API à tela, sem a mensagem interna", async () => {
    stubFetch(Response.json({ error: { code: "conta_existente", message: "detalhe" } }, { status: 409 }));
    const response = await createAccount.POST(await form("/admin/x", { email: "a@b.org", display_name: "A", plan: "piloto" }));
    expect(response.headers.get("location")).toBe(`${PORTAL}/admin?erro=conta_existente`);
  });

  it("recusa campos inválidos sem chamar a API", async () => {
    const fetch = stubFetch();
    for (const [route, fields] of [
      [createAccount, { email: "sem-arroba", display_name: "A", plan: "p" }],
      [status, { email: "a@b.org", status: "apagada", reason: "x" }],
      [status, { email: "a@b.org", status: "suspensa", reason: " " }],
      [status, { email: "a@b.org", status: "suspensa", reason: "x".repeat(201) }],
      [revoke, { prefix: "../x", reason: "x" }],
    ] as const) {
      const response = await route.POST(await form("/admin/x", fields));
      expect(response.headers.get("location")).toBe(`${PORTAL}/admin?erro=requisicao_invalida`);
    }
    expect(fetch).not.toHaveBeenCalled();
  });

  it("volta só para telas de /admin", () => {
    for (const ok of ["/admin", "/admin/uso", "/admin/planos", "/admin/auditoria?limite=200", "/admin/contas/9f0-a_b"]) expect(safeReturn(ok)).toBe(ok);
    for (const bad of [null, "", "//alheio.exemplo", "https://alheio.exemplo", "/admin/../conta", "/admin/contas/a/b", "/admin?x=1", "/adminX"]) {
      expect(safeReturn(bad)).toBe("/admin");
    }
  });

  it("emite a chave uma vez, sem guardá-la em cookie", async () => {
    const created = { prefix: "abcdefgh", key: `odb_abcdefgh_${"z".repeat(43)}`, expires_at: "2027-12-27T00:00:00Z" };
    const fetch = stubFetch(Response.json(created, { status: 201 }));
    const response = await keys.POST(await json({ email: "a@b.org", label: " BI ", days: 90 }));
    expect(response.status).toBe(201);
    expect(response.headers.get("cache-control")).toBe("no-store");
    expect(response.headers.get("set-cookie")).toBeNull();
    expect(await response.json()).toEqual({ created });
    expect(JSON.parse(String(fetch.mock.calls[0]![1].body))).toEqual({ email: "a@b.org", label: "BI", days: 90 });
    for (const body of [{ email: "a@b.org", label: "x", days: 367 }, { email: "x", label: "x", days: 1 }, { email: "a@b.org", label: " ", days: 1 }]) {
      expect((await keys.POST(await json(body))).status).toBe(400);
    }
    expect(fetch).toHaveBeenCalledTimes(1);
  });
});

describe("renovação", () => {
  it("renova com o cliente odb-admin e volta à tela", async () => {
    const fetch = stubFetch(tokens(ADMIN_TOKEN));
    const response = await renew.GET(request("/admin/renovar?volta=%2Fadmin%2Fuso", { cookie: await cookie({ atExp: Date.now() + 5_000 }) }));
    expect(response.headers.get("location")).toBe(`${PORTAL}/admin/uso`);
    expect(new URLSearchParams(String(fetch.mock.calls[0]![1].body)).get("client_id")).toBe("odb-admin");
    expect(sessionValue(response)!.value).not.toBe("");
  });

  it("token renovado sem segundo fator ou sem papel encerra a sessão", async () => {
    for (const claims of [{ acr: "senha", realm_access: { roles: ["odb-admin"] } }, { acr: "otp", realm_access: { roles: [] } }]) {
      stubFetch(tokens(jwt(claims)));
      const response = await renew.GET(request("/admin/renovar", { cookie: await cookie({ atExp: Date.now() }) }));
      expect(response.headers.get("location")).toBe(`${PORTAL}/admin?erro=expirada`);
      expect(sessionValue(response)).toMatchObject({ value: "", maxAge: 0 });
    }
  });

  it("sair encerra no Keycloak e apaga os cookies de /admin", async () => {
    const fetch = stubFetch(new Response(null, { status: 204 }));
    const response = await signOut.POST(await form("/admin/sair", {}));
    expect(response.status).toBe(303);
    expect(response.headers.get("location")).toBe(`${PORTAL}/admin`);
    expect(new URLSearchParams(String(fetch.mock.calls[0]![1].body)).get("client_id")).toBe("odb-admin");
    expect(sessionValue(response)).toMatchObject({ value: "", maxAge: 0 });
  });
});
