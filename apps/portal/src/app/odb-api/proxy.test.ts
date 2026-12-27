import { NextRequest } from "next/server";
import { afterEach, describe, expect, it, vi } from "vitest";

import { GET, MAX_BODY_BYTES, POST } from "./[...path]/route";

afterEach(() => vi.unstubAllGlobals());

describe("proxy das contas", () => {
  it("encaminha o dicionário versionado e recusa sua escrita", async () => {
    const fetch = vi.fn().mockResolvedValue(new Response("{}"));
    vi.stubGlobal("fetch", fetch);
    const params = Promise.resolve({ path: ["dictionaries", "nascidos_vivos"] });
    const response = await GET(new NextRequest("http://portal/odb-api/dictionaries/nascidos_vivos"), { params });
    expect(response.status).toBe(200);
    expect(fetch.mock.calls[0]![0]).toMatch(/\/api\/v1\/dictionaries\/nascidos_vivos$/);
    const refused = await POST(new NextRequest("http://portal/odb-api/dictionaries", { method: "POST" }), { params });
    expect(refused.status).toBe(405);
    expect(fetch).toHaveBeenCalledTimes(1);
  });
  it("preserva a proteção de indexação e o release da ficha", async () => {
    const fetch = vi.fn().mockResolvedValue(new Response("{}", { headers: { "X-Robots-Tag": "noindex, nofollow", "X-ODB-Release": "candidato" } }));
    vi.stubGlobal("fetch", fetch);
    const response = await GET(new NextRequest("http://portal/odb-api/contas/favorecidos/0123456789abcdef?periods=2025"), { params: Promise.resolve({ path: ["contas", "favorecidos", "0123456789abcdef"] }) });
    expect(response.headers.get("x-robots-tag")).toBe("noindex, nofollow");
    expect(response.headers.get("x-odb-release")).toBe("candidato");
    expect(fetch.mock.calls[0]![0]).toMatch(/\/api\/v1\/contas\/favorecidos\/0123456789abcdef\?periods=2025$/);
  });
  it("não encaminha escrita para as contas", async () => {
    const fetch = vi.fn();
    vi.stubGlobal("fetch", fetch);
    const response = await POST(new NextRequest("http://portal/odb-api/contas/ranking", { method: "POST" }), { params: Promise.resolve({ path: ["contas", "ranking"] }) });
    expect(response.status).toBe(405);
    expect(fetch).not.toHaveBeenCalled();
  });
  it("não encaminha a navegação completa do release, só a busca leve", async () => {
    const fetch = vi.fn().mockResolvedValue(new Response("{}"));
    vi.stubGlobal("fetch", fetch);
    for (const path of [["portal", "navigation"], ["Portal", "Navigation"]]) {
      const response = await GET(new NextRequest(`http://portal/odb-api/${path.join("/")}`), { params: Promise.resolve({ path }) });
      expect(response.status).toBe(404);
    }
    expect(fetch).not.toHaveBeenCalled();
    const index = await GET(new NextRequest("http://portal/odb-api/portal/index"), { params: Promise.resolve({ path: ["portal", "index"] }) });
    expect(index.status).toBe(200);
    expect(fetch.mock.calls[0]![0]).toMatch(/\/api\/v1\/portal\/index$/);
  });
  it("recusa corpo de exportação acima do teto sem chamar a API (V7)", async () => {
    const fetch = vi.fn().mockResolvedValue(new Response("{}"));
    vi.stubGlobal("fetch", fetch);
    const params = Promise.resolve({ path: ["exports"] });
    const big = JSON.stringify({ kpi_id: "x", level: "uf", categories: ["a".repeat(MAX_BODY_BYTES)] });
    const refused = await POST(new NextRequest("http://portal/odb-api/exports", { method: "POST", body: big }), { params });
    expect(refused.status).toBe(413);
    // Sem Content-Length confiável: a leitura em partes também para no teto.
    const stream = new ReadableStream<Uint8Array>({
      start(c) {
        for (let i = 0; i < 20; i++) c.enqueue(new Uint8Array(8 * 1024).fill(32));
        c.close();
      },
    });
    const streamed = await POST(new NextRequest("http://portal/odb-api/exports", { method: "POST", body: stream, duplex: "half" } as unknown as ConstructorParameters<typeof NextRequest>[1]), { params });
    expect(streamed.status).toBe(413);
    expect(fetch).not.toHaveBeenCalled();
    const ok = await POST(new NextRequest("http://portal/odb-api/exports", { method: "POST", body: JSON.stringify({ kpi_id: "x", level: "uf", format: "bi" }) }), { params });
    expect(ok.status).toBe(200);
    expect(JSON.parse(String(fetch.mock.calls[0]![1].body))).toMatchObject({ format: "bi" });
  });
});
