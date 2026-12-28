// @vitest-environment node
import { createHash } from "node:crypto";

import { afterEach, describe, expect, it, vi } from "vitest";

import { errorKey, ERROR_CODES } from "./apiExterna";
import { identityConfig, identityEnabled } from "./config";
import { codeChallenge, randomToken } from "./oidc";
import { seal, unseal } from "./seal";
import { refreshSession } from "./session";

const SECRET = "s".repeat(32);

afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
});

describe("cookie cifrado", () => {
  const data = { at: "token-de-acesso", exp: Date.now() + 60_000 };

  it("cifra e decifra sem deixar o conteúdo legível", async () => {
    const value = await seal(data, "sessao", SECRET);
    expect(value).not.toContain("token-de-acesso");
    expect(Buffer.from(value.split(".")[1]!, "base64url").toString("latin1")).not.toContain("token-de-acesso");
    expect(await unseal(value, "sessao", SECRET)).toEqual(data);
    expect(await seal(data, "sessao", SECRET)).not.toBe(value);
  });

  it("recusa cookie adulterado, de outra finalidade, de outro segredo, vencido ou malformado", async () => {
    const value = await seal(data, "sessao", SECRET);
    const [iv, body] = value.split(".") as [string, string];
    const flip = (text: string, at: number) => text.slice(0, at) + (text[at] === "A" ? "B" : "A") + text.slice(at + 1);
    expect(await unseal(`${iv}.${flip(body, 3)}`, "sessao", SECRET)).toBeNull();
    expect(await unseal(`${flip(iv, 3)}.${body}`, "sessao", SECRET)).toBeNull();
    expect(await unseal(value, "fluxo", SECRET)).toBeNull();
    expect(await unseal(value, "sessao", "x".repeat(32))).toBeNull();
    expect(await unseal(await seal({ exp: Date.now() - 1 }, "sessao", SECRET), "sessao", SECRET)).toBeNull();
    for (const bad of [undefined, "", "abc", "a.b.c", "!!.??"]) expect(await unseal(bad, "sessao", SECRET)).toBeNull();
  });
});

describe("PKCE", () => {
  it("o code_challenge é o S256 do verifier (vetor da RFC 7636)", async () => {
    expect(await codeChallenge("dBjftJeZ4CVP-mB92K27uhbJU1c-hn1tdkrZr3k7jzGBr4")).toBe(
      createHash("sha256").update("dBjftJeZ4CVP-mB92K27uhbJU1c-hn1tdkrZr3k7jzGBr4").digest("base64url"),
    );
    expect(await codeChallenge("dBjftJeZ4CVP-mB92K27uhbJU1c-hQ0Njw5LDj0ZVEZEj8cB")).toMatch(/^[A-Za-z0-9_-]{43}$/);
    const verifier = randomToken();
    expect(verifier).toMatch(/^[A-Za-z0-9_-]{43}$/);
    expect(await codeChallenge(verifier)).toBe(createHash("sha256").update(verifier).digest("base64url"));
    expect(randomToken()).not.toBe(verifier);
  });
});

describe("configuração", () => {
  const set = (portal: string, secret = SECRET) => {
    vi.stubEnv("ODB_KEYCLOAK_PUBLIC_URL", "https://api.exemplo/auth/");
    vi.stubEnv("ODB_KEYCLOAK_INTERNAL_URL", "http://keycloak:8080/auth");
    vi.stubEnv("ODB_API_EXTERNA_INTERNAL_URL", "http://api-externa:8000");
    vi.stubEnv("ODB_PORTAL_PUBLIC_URL", portal);
    vi.stubEnv("ODB_PORTAL_SESSION_SECRET", secret);
  };

  it("só liga com o valor exato true", () => {
    for (const value of [undefined, "", "1", "TRUE", "false"]) {
      vi.stubEnv("ODB_IDENTITY_ENABLED", value);
      expect(identityEnabled()).toBe(false);
    }
    vi.stubEnv("ODB_IDENTITY_ENABLED", "true");
    expect(identityEnabled()).toBe(true);
  });

  it("usa Secure, exceto em http local", () => {
    for (const [url, secure] of [
      ["http://127.0.0.1:3000", false],
      ["http://localhost", false],
      ["https://localhost", true],
      ["http://192.0.2.10", true],
      ["https://beta.opendatabrasil.org", true],
    ] as const) {
      set(url);
      expect(identityConfig().secureCookies).toBe(secure);
    }
    expect(identityConfig().keycloakPublicUrl).toBe("https://api.exemplo/auth");
  });

  it("recusa segredo curto sem mostrar o valor", () => {
    set("http://localhost", "curto-demais");
    expect(() => identityConfig()).toThrow(/ODB_PORTAL_SESSION_SECRET/);
    expect(() => identityConfig()).not.toThrow(/curto-demais/);
  });
});

describe("renovação", () => {
  it("pedidos simultâneos usam o refresh token uma vez só", async () => {
    const fetch = vi.fn(async () => Response.json({ access_token: "novo", refresh_token: "r2", expires_in: 300, refresh_expires_in: 1800 }));
    vi.stubGlobal("fetch", fetch);
    const config = { keycloakInternalUrl: "http://kc" } as Parameters<typeof refreshSession>[0];
    const old = { at: "velho", rt: "r-unico", atExp: 0, exp: Date.now() + 60_000 };
    const [a, b] = await Promise.all([refreshSession(config, old), refreshSession(config, old)]);
    expect(a?.at).toBe("novo");
    expect(b).toBe(a);
    expect(await refreshSession(config, old)).toBe(a);
    expect(fetch).toHaveBeenCalledTimes(1);
  });
});

describe("códigos de erro", () => {
  it("mantém os do contrato e generaliza os demais", () => {
    for (const code of ERROR_CODES) expect(errorKey(code)).toBe(code);
    for (const code of ["quota_excedida", "", "erro", "indisponivel"]) expect(errorKey(code)).toBe("generico");
  });
});
