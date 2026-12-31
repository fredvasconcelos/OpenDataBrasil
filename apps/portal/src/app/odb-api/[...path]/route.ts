// Proxy restrito para a API interna: o navegador nunca fala com a API nem com o
// banco diretamente. Só os prefixos e métodos da lista passam.
import { NextRequest } from "next/server";

const ALLOWED = new Set([
  "portal",
  "kpis",
  "geometries",
  "geographies",
  "indicators",
  "datasets",
  "dictionaries",
  "sources",
  "release",
  "exports",
  "metrics",
  "contas",
]);
// Rotas internas da Fábrica que o navegador não usa: a navegação completa do release
// (~140 MB, ~2 GB de memória na API) alimenta só o gerador do catálogo em camadas
// (ADR-0046), lido direto da API na rede interna. Pelo portal, 404 como rota inexistente.
const BLOCKED = new Set(["portal/navigation"]);
// x-odb-kpi e x-odb-format: o log do Caddy lê da resposta da exportação para contar downloads (ADR-0027).
const PASS_HEADERS = [
  "content-type",
  "content-disposition",
  "etag",
  "cache-control",
  "vary",
  "x-odb-release",
  "x-odb-kpi",
  "x-odb-format",
  // Modelo do pacote (plano ou estrela); o formato bi virou csv + estrela (ADR-0068).
  "x-odb-modelo",
  "allow",
  "retry-after",
  "x-robots-tag",
];

function target(path: string[], search: string): string | null {
  const first = path[0];
  if (!first || !ALLOWED.has(first) || path.some((p) => p === ".." || p.includes("/"))) return null;
  if (BLOCKED.has(path.map((p) => p.toLowerCase()).join("/"))) return null;
  const internal = (process.env.ODB_API_INTERNAL_URL ?? "http://localhost:8000").replace(/\/$/, "");
  return `${internal}/api/v1/${path.map(encodeURIComponent).join("/")}${search}`;
}

async function forward(request: NextRequest, path: string[], init: RequestInit): Promise<Response> {
  const url = target(path, request.nextUrl.search);
  if (!url) {
    return Response.json({ error: { code: "not_found", message: "rota inexistente" } }, { status: 404 });
  }
  const headers = new Headers({ Accept: request.headers.get("accept") ?? "application/json" });
  const etag = request.headers.get("if-none-match");
  if (etag) headers.set("If-None-Match", etag);
  if (init.body) headers.set("Content-Type", "application/json");
  // IP do visitante anotado pelo proxy de borda (Caddy): a API limita por cliente e só
  // aceita este cabeçalho vindo da rede interna (ODB_API_TRUSTED_PROXIES).
  const forwarded = request.headers.get("x-forwarded-for");
  if (forwarded) headers.set("X-Forwarded-For", forwarded);
  const upstream = await fetch(url, { ...init, headers, cache: "no-store" });
  const out = new Headers();
  for (const name of PASS_HEADERS) {
    const value = upstream.headers.get(name);
    if (value) out.set(name, value);
  }
  return new Response(upstream.status === 304 ? null : upstream.body, { status: upstream.status, headers: out });
}

export async function GET(request: NextRequest, ctx: { params: Promise<{ path: string[] }> }) {
  return forward(request, (await ctx.params).path, { method: "GET" });
}

// V7 (relatório de 13/12/2026): o corpo do POST tem teto. O maior pedido de exportação
// legítimo (500 categorias) tem cerca de 10 KiB; acima de 64 KiB, 413 sem ler o resto.
export const MAX_BODY_BYTES = 64 * 1024;

async function readLimited(request: NextRequest, max: number): Promise<string | null> {
  const declared = Number(request.headers.get("content-length") ?? "0");
  if (declared > max) return null;
  if (!request.body) return "";
  const reader = request.body.getReader();
  const chunks: Uint8Array[] = [];
  let size = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    size += value.byteLength;
    if (size > max) {
      await reader.cancel();
      return null;
    }
    chunks.push(value);
  }
  return new TextDecoder().decode(Buffer.concat(chunks));
}

export async function POST(request: NextRequest, ctx: { params: Promise<{ path: string[] }> }) {
  const { path } = await ctx.params;
  if (path[0] !== "exports") return notAllowed(path);
  const body = await readLimited(request, MAX_BODY_BYTES);
  if (body === null) {
    return Response.json({ error: { code: "too_large", message: "pedido grande demais" } }, { status: 413 });
  }
  return forward(request, path, { method: "POST", body });
}

// Métodos que o proxy não repassa: 405 com o Allow da rota (RFC 9110); rota inexistente: 404.
function notAllowed(path: string[]): Response {
  if (target(path, "") === null) {
    return Response.json({ error: { code: "not_found", message: "rota inexistente" } }, { status: 404 });
  }
  return Response.json(
    { error: { code: "method_not_allowed", message: "método não permitido" } },
    { status: 405, headers: { Allow: path[0] === "exports" ? "POST" : "GET, HEAD" } },
  );
}

async function refuse(_request: NextRequest, ctx: { params: Promise<{ path: string[] }> }) {
  return notAllowed((await ctx.params).path);
}

export { refuse as PUT, refuse as PATCH, refuse as DELETE };

// OPTIONS com os métodos exatos da rota (o automático do Next anunciaria todos os do arquivo).
export async function OPTIONS(_request: NextRequest, ctx: { params: Promise<{ path: string[] }> }) {
  const { path } = await ctx.params;
  if (target(path, "") === null) {
    return Response.json({ error: { code: "not_found", message: "rota inexistente" } }, { status: 404 });
  }
  return new Response(null, {
    status: 204,
    headers: { Allow: path[0] === "exports" ? "POST, OPTIONS" : "GET, HEAD, OPTIONS" },
  });
}
