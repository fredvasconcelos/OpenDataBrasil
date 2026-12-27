// @vitest-environment node
import { createHash } from "node:crypto";

import { NextRequest, type NextResponse } from "next/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { identityConfig } from "@/lib/identity/config";
import { seal } from "@/lib/identity/seal";
import { FLOW_COOKIE, readSession, type Session } from "@/lib/identity/session";

import * as revoke from "./chaves/[prefix]/revogar/route";
import * as keys from "./chaves/route";
import * as start from "./entrar/route";
import * as renew from "./renovar/route";
import * as callback from "./retorno/route";
import * as signOut from "./sair/route";
import * as status from "./situacao/route";
import * as terms from "./termos/route";

const PORTAL = "https://portal.exemplo";
// Portal em HTTPS: o cookie de sessão leva o prefixo __Host- (Path=/, sem Domain).
const SESSION_COOKIE = "__Host-odb_sessao";
// Segredo fictício de 36 bytes (o mínimo é 32).
const SECRET = "teste-".repeat(6);

beforeEach(() => {
  vi.stubEnv("ODB_IDENTITY_ENABLED", "true");
  vi.stubEnv("ODB_KEYCLOAK_PUBLIC_URL", "https://api.exemplo/auth");
  vi.stubEnv("ODB_KEYCLOAK_INTERNAL_URL", "http://keycloak:8080/auth");
  vi.stubEnv("ODB_API_EXTERNA_INTERNAL_URL", "http://api-externa:8000");
  vi.stubEnv("ODB_PORTAL_PUBLIC_URL", PORTAL);
  vi.stubEnv("ODB_PORTAL_SESSION_SECRET", SECRET);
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

let serial = 0;
/** Sessão nova a cada teste: a renovação guarda o resultado por refresh token. */
async function sessionCookie(patch: Partial<Session> = {}) {
  serial += 1;
  const session: Session = { at: "acesso-1", rt: `refresh-${serial}`, atExp: Date.now() + 300_000, exp: Date.now() + 1_800_000, ...patch };
  return { [SESSION_COOKIE]: await seal(session, "sessao", SECRET) };
}

const post = async (path: string, body: unknown, patch: Partial<Session> = {}, origin = PORTAL) =>
  request(path, {
    method: "POST",
    cookie: await sessionCookie(patch),
    headers: { origin, "content-type": "application/json" },
    body: JSON.stringify(body),
  });

const idToken = (nonce: string) => `x.${Buffer.from(JSON.stringify({ nonce })).toString("base64url")}.y`;
const tokenResponse = (extra: Record<string, unknown> = {}) =>
  Response.json({ access_token: "acesso-2", refresh_token: "refresh-novo", expires_in: 300, refresh_expires_in: 1800, ...extra });
const ACCOUNT = { email: "a@b.org", keys: [] };
const KEY = `odb_abcdefgh_${"z".repeat(43)}`;
const CREATED = { prefix: "abcdefgh", key: KEY, expires_at: "2027-12-27T00:00:00Z" };

async function startLogin() {
  const response = await start.GET();
  const url = new URL(response.headers.get("location")!);
  return { response, url, flow: { [FLOW_COOKIE]: (response as NextResponse).cookies.get(FLOW_COOKIE)!.value } };
}

const noCookieValue = (response: Response, name: string) =>
  expect((response as NextResponse).cookies.get(name)).toMatchObject({ value: "", maxAge: 0 });

describe("identidade desligada", () => {
  const all = [start, callback, signOut, renew, status, terms, keys, revoke];

  it("desligada, as rotas novas respondem 404 (a situação, 204 com off), sem chamar nada", async () => {
    vi.stubEnv("ODB_IDENTITY_ENABLED", "false");
    const fetch = stubFetch();
    const context = { params: Promise.resolve({ prefix: "abcdefgh" }) };
    for (const route of all) {
      for (const method of ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"] as const) {
        const handler = (route as unknown as Record<string, (r: NextRequest, c: unknown) => Response | Promise<Response>>)[method];
        expect(handler, method).toBeTypeOf("function");
        const response = await handler!(request("/conta", { method, headers: { origin: PORTAL } }), context);
        if (route === status && method === "GET") {
          // A situação responde sempre 204: desligada, só o cabeçalho muda.
          expect(response.status).toBe(204);
          expect(response.headers.get("x-odb-identidade")).toBe("off");
        } else {
          expect(response.status).toBe(404);
        }
        expect(response.headers.get("cache-control")).toBe("no-store");
        expect(response.headers.get("set-cookie")).toBeNull();
      }
    }
    expect(fetch).not.toHaveBeenCalled();
  });

  it("ligada, a situação é 204 e método errado é 405", async () => {
    const situation = status.GET();
    expect(situation.status).toBe(204);
    expect(situation.headers.get("x-odb-identidade")).toBe("on");
    const refused = (signOut as unknown as { GET: () => Response }).GET();
    expect(refused.status).toBe(405);
    expect(refused.headers.get("allow")).toBe("POST");
  });
});

describe("entrar e retorno", () => {
  it("vai ao Keycloak público com PKCE S256 e guarda o fluxo num cookie restrito", async () => {
    const { response, url, flow } = await startLogin();
    expect(response.headers.get("cache-control")).toBe("no-store");
    expect(url.origin + url.pathname).toBe("https://api.exemplo/auth/realms/odb/protocol/openid-connect/auth");
    expect(Object.fromEntries(url.searchParams)).toMatchObject({
      response_type: "code",
      client_id: "odb-portal",
      redirect_uri: `${PORTAL}/conta/retorno`,
      scope: "openid email profile",
      code_challenge_method: "S256",
    });
    expect((response as NextResponse).cookies.get(FLOW_COOKIE)).toMatchObject({
      httpOnly: true,
      secure: true,
      sameSite: "lax",
      path: "/conta",
      maxAge: 600,
    });
    expect(flow[FLOW_COOKIE]).not.toContain(url.searchParams.get("state"));
  });

  it("com ?cadastro=1 abre o formulário de cadastro, com o mesmo PKCE", async () => {
    const response = await start.GET(request("/conta/entrar?cadastro=1"));
    const url = new URL(response.headers.get("location")!);
    expect(url.pathname).toBe("/auth/realms/odb/protocol/openid-connect/registrations");
    expect(Object.fromEntries(url.searchParams)).toMatchObject({
      client_id: "odb-portal",
      redirect_uri: `${PORTAL}/conta/retorno`,
      code_challenge_method: "S256",
    });
    expect((response as NextResponse).cookies.get(FLOW_COOKIE)?.value).toBeTruthy();
    const login = await start.GET(request("/conta/entrar?cadastro=0"));
    expect(new URL(login.headers.get("location")!).pathname).toBe("/auth/realms/odb/protocol/openid-connect/auth");
  });

  it("troca o código com o verifier do desafio e grava a sessão cifrada", async () => {
    const { url, flow } = await startLogin();
    const fetch = stubFetch(tokenResponse({ id_token: idToken(url.searchParams.get("nonce")!) }));
    const response = await callback.GET(request(`/conta/retorno?code=c1&state=${url.searchParams.get("state")}`, { cookie: flow }));
    expect(response.headers.get("location")).toBe(`${PORTAL}/conta`);

    const [target, init] = fetch.mock.calls[0]!;
    expect(target).toBe("http://keycloak:8080/auth/realms/odb/protocol/openid-connect/token");
    const sent = new URLSearchParams(String(init.body));
    expect(sent.get("grant_type")).toBe("authorization_code");
    expect(sent.get("code")).toBe("c1");
    expect(createHash("sha256").update(sent.get("code_verifier")!).digest("base64url")).toBe(url.searchParams.get("code_challenge"));

    const cookie = (response as NextResponse).cookies.get(SESSION_COOKIE)!;
    expect(cookie).toMatchObject({ httpOnly: true, secure: true, sameSite: "lax", path: "/" });
    expect(cookie.maxAge).toBeGreaterThan(1790);
    expect(cookie.maxAge).toBeLessThanOrEqual(1800);
    expect(cookie.value).not.toContain("acesso-2");
    expect(await readSession(identityConfig(), cookie.value)).toMatchObject({ at: "acesso-2", rt: "refresh-novo" });
    noCookieValue(response, FLOW_COOKIE);
  });

  it("recusa state divergente ou sem cookie de fluxo, sem falar com o Keycloak", async () => {
    const { flow } = await startLogin();
    const fetch = stubFetch();
    for (const [query, cookie] of [
      ["code=c1&state=outro", flow],
      ["code=c1&state=outro", undefined],
      ["error=access_denied", flow],
    ] as const) {
      const response = await callback.GET(request(`/conta/retorno?${query}`, { cookie }));
      expect(response.headers.get("location")).toBe(`${PORTAL}/conta?erro=login`);
      expect((response as NextResponse).cookies.get(SESSION_COOKIE)).toBeUndefined();
    }
    expect(fetch).not.toHaveBeenCalled();
  });

  it("recusa id_token de outro pedido e resposta de erro do Keycloak", async () => {
    for (const answer of [tokenResponse({ id_token: idToken("outro") }), new Response("{}", { status: 400 })]) {
      const { url, flow } = await startLogin();
      stubFetch(answer);
      const response = await callback.GET(request(`/conta/retorno?code=c1&state=${url.searchParams.get("state")}`, { cookie: flow }));
      expect(response.headers.get("location")).toBe(`${PORTAL}/conta?erro=login`);
      expect((response as NextResponse).cookies.get(SESSION_COOKIE)).toBeUndefined();
    }
  });
});

describe("renovar e sair", () => {
  it("renova perto do vencimento e grava o refresh token novo", async () => {
    const fetch = stubFetch(tokenResponse());
    const response = await renew.GET(request("/conta/renovar", { cookie: await sessionCookie({ atExp: Date.now() + 10_000 }) }));
    expect(response.headers.get("location")).toBe(`${PORTAL}/conta`);
    expect(new URLSearchParams(String(fetch.mock.calls[0]![1].body)).get("grant_type")).toBe("refresh_token");
    const value = (response as NextResponse).cookies.get(SESSION_COOKIE)!.value;
    expect(await readSession(identityConfig(), value)).toMatchObject({ at: "acesso-2", rt: "refresh-novo" });
  });

  it("apaga a sessão e pede novo login se a renovação falhar ou o token nascer vencendo", async () => {
    for (const answer of [new Response("{}", { status: 400 }), tokenResponse({ expires_in: 5 })]) {
      stubFetch(answer);
      const response = await renew.GET(request("/conta/renovar", { cookie: await sessionCookie({ atExp: Date.now() }) }));
      expect(response.headers.get("location")).toBe(`${PORTAL}/conta?erro=expirada`);
      noCookieValue(response, SESSION_COOKIE);
    }
  });

  it("sair encerra a sessão no Keycloak, apaga o cookie e volta ao início", async () => {
    const fetch = stubFetch(new Response(null, { status: 204 }));
    const response = await signOut.POST(request("/conta/sair", { method: "POST", cookie: await sessionCookie(), headers: { origin: PORTAL } }));
    expect(response.status).toBe(303);
    expect(response.headers.get("location")).toBe(`${PORTAL}/`);
    expect(fetch.mock.calls[0]![0]).toBe("http://keycloak:8080/auth/realms/odb/protocol/openid-connect/logout");
    expect(new URLSearchParams(String(fetch.mock.calls[0]![1].body)).get("client_id")).toBe("odb-portal");
    expect(new URLSearchParams(String(fetch.mock.calls[0]![1].body)).get("refresh_token")).toMatch(/^refresh-/);
    noCookieValue(response, SESSION_COOKIE);
  });

  it("sair de outra origem é recusado", async () => {
    const fetch = stubFetch();
    const response = await signOut.POST(
      request("/conta/sair", { method: "POST", cookie: await sessionCookie(), headers: { origin: "https://alheio.exemplo" } }),
    );
    expect(response.status).toBe(403);
    expect(response.headers.get("set-cookie")).toBeNull();
    expect(fetch).not.toHaveBeenCalled();
  });
});

describe("ações da conta", () => {
  const context = { params: Promise.resolve({ prefix: "abcdefgh" }) };

  it("criar repassa o token, devolve a chave uma vez e não a guarda em cookie", async () => {
    const fetch = stubFetch(Response.json(CREATED, { status: 201 }), Response.json(ACCOUNT));
    const response = await keys.POST(await post("/conta/chaves", { label: "  Power BI ", days: 90 }));
    expect(response.status).toBe(201);
    expect(response.headers.get("cache-control")).toBe("no-store");
    expect(response.headers.get("set-cookie")).toBeNull();
    expect(await response.json()).toEqual({ created: CREATED, account: ACCOUNT });

    const [target, init] = fetch.mock.calls[0]!;
    expect(target).toBe("http://api-externa:8000/api/v1/conta/chaves");
    expect(init.method).toBe("POST");
    expect(new Headers(init.headers).get("authorization")).toBe("Bearer acesso-1");
    expect(JSON.parse(String(init.body))).toEqual({ label: "Power BI", days: 90 });
    expect(fetch.mock.calls[1]![0]).toBe("http://api-externa:8000/api/v1/conta");
    expect(new Headers(fetch.mock.calls[1]![1].headers).get("authorization")).toBe("Bearer acesso-1");
  });

  it("entrega a chave mesmo que a releitura da conta falhe", async () => {
    stubFetch(Response.json(CREATED, { status: 201 }), new Response("erro", { status: 500 }));
    const response = await keys.POST(await post("/conta/chaves", { label: "x", days: 30 }));
    expect(await response.json()).toEqual({ created: CREATED, account: null });
  });

  it("renova antes de chamar a API e grava o cookie mesmo quando a ação falha", async () => {
    const fetch = stubFetch(tokenResponse(), Response.json({ error: { code: "limite_de_chaves", message: "x" } }, { status: 409 }));
    const response = await keys.POST(await post("/conta/chaves", { label: "x", days: 30 }, { atExp: Date.now() + 10_000 }));
    expect(response.status).toBe(409);
    expect(await response.json()).toEqual({ error: { code: "limite_de_chaves" } });
    expect(new Headers(fetch.mock.calls[1]![1].headers).get("authorization")).toBe("Bearer acesso-2");
    expect((response as NextResponse).cookies.get(SESSION_COOKIE)!.value).not.toBe("");
  });

  it("sem sessão ou com renovação recusada: 401 token_invalido e cookie apagado", async () => {
    stubFetch(new Response("{}", { status: 400 }));
    for (const req of [
      await post("/conta/chaves", { label: "x", days: 30 }, { atExp: Date.now() }),
      request("/conta/chaves", { method: "POST", headers: { origin: PORTAL, "content-type": "application/json" }, body: "{}" }),
    ]) {
      const response = await keys.POST(req);
      expect(response.status).toBe(401);
      expect(await response.json()).toEqual({ error: { code: "token_invalido" } });
      noCookieValue(response, SESSION_COOKIE);
    }
  });

  it("recusa outra origem, corpo que não é JSON, grande demais ou inválido, sem chamar a API", async () => {
    const fetch = stubFetch();
    for (const origin of ["https://alheio.exemplo", "null", `${PORTAL}.alheio`]) {
      expect((await keys.POST(await post("/conta/chaves", { label: "x", days: 30 }, {}, origin))).status).toBe(403);
    }
    const form = request("/conta/chaves", {
      method: "POST",
      cookie: await sessionCookie(),
      headers: { origin: PORTAL, "content-type": "text/plain" },
      body: '{"label":"x","days":30}',
    });
    expect((await keys.POST(form)).status).toBe(400);
    for (const body of [{ label: " ", days: 30 }, { label: "x".repeat(81), days: 30 }, { label: "x", days: 0 }, { label: "x", days: 367 }, { label: "x", days: "30" }, { label: "x".repeat(5000), days: 30 }]) {
      expect((await keys.POST(await post("/conta/chaves", body))).status).toBe(400);
    }
    expect(fetch).not.toHaveBeenCalled();
  });

  it("aceita os termos e revoga pelo prefixo, com o contrato exato", async () => {
    let fetch = stubFetch(new Response(null, { status: 204 }), Response.json(ACCOUNT));
    let response = await terms.POST(await post("/conta/termos", { version: "2026-12" }));
    expect(response.status).toBe(200);
    expect(fetch.mock.calls[0]![0]).toBe("http://api-externa:8000/api/v1/conta/termos");
    expect(JSON.parse(String(fetch.mock.calls[0]![1].body))).toEqual({ version: "2026-12" });

    fetch = stubFetch(new Response(null, { status: 204 }), Response.json(ACCOUNT));
    response = await revoke.POST(await post("/conta/chaves/abcdefgh/revogar", { reason: null }), context);
    expect(await response.json()).toEqual({ account: ACCOUNT });
    expect(fetch.mock.calls[0]![0]).toBe("http://api-externa:8000/api/v1/conta/chaves/abcdefgh/revogar");
    expect(JSON.parse(String(fetch.mock.calls[0]![1].body))).toEqual({ reason: null });
    expect(new Headers(fetch.mock.calls[0]![1].headers).get("authorization")).toBe("Bearer acesso-1");
  });

  it("prefixo fora do formato não chega à API", async () => {
    const fetch = stubFetch();
    const response = await revoke.POST(await post("/conta/chaves/x/revogar", { reason: null }), { params: Promise.resolve({ prefix: "../x" }) });
    expect(response.status).toBe(404);
    expect(fetch).not.toHaveBeenCalled();
  });

  it("API fora do ar vira erro sem detalhe", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("ECONNREFUSED http://api-externa:8000")));
    const response = await keys.POST(await post("/conta/chaves", { label: "x", days: 30 }));
    expect(response.status).toBe(502);
    expect(await response.json()).toEqual({ error: { code: "indisponivel" } });
  });
});
