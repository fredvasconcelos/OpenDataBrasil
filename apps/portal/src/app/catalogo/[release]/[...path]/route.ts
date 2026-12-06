// Serve o catálogo em camadas de um release (ADR-0046, E1). Os arquivos vêm prontos da
// Fábrica; aqui só se lê. O release está na URL, então a resposta é imutável: um release
// novo tem outra URL. Só os nomes da lista passam (sem caminhos arbitrários).
// O servidor do Next não comprime respostas de rotas: a compressão gzip é feita aqui, uma vez
// por arquivo, e guardada em memória (a L1 do acervo integral cai de 3 MB para ~260 KB).
import { readFile, stat } from "node:fs/promises";
import { gzipSync } from "node:zlib";

import { layerFile } from "@/lib/catalogServer";

const notFound = () => Response.json({ error: { code: "not_found", message: "camada inexistente" } }, { status: 404 });
const compressed = new Map<string, Uint8Array>();

export async function GET(request: Request, ctx: { params: Promise<{ release: string; path: string[] }> }) {
  const { release, path } = await ctx.params;
  const where = layerFile(release, path.join("/"));
  if (!where) return notFound();
  const headers: Record<string, string> = {
    "Content-Type": "application/json; charset=utf-8",
    "Cache-Control": "public, max-age=31536000, immutable",
    Vary: "Accept-Encoding",
  };
  try {
    if (/\bgzip\b/.test(request.headers.get("accept-encoding") ?? "")) {
      const key = `${where}@${(await stat(where)).mtimeMs}`;
      let body = compressed.get(key);
      if (!body) {
        body = new Uint8Array(gzipSync(await readFile(where), { level: 9 }));
        compressed.set(key, body);
      }
      return new Response(body as BodyInit, { headers: { ...headers, "Content-Encoding": "gzip" } });
    }
    return new Response(new Uint8Array(await readFile(where)) as BodyInit, { headers });
  } catch {
    return notFound();
  }
}
