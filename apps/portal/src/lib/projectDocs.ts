// Documentos públicos do projeto lidos no build (ADR-0049). Na imagem, o Dockerfile copia
// ROADMAP.md, DEVLOG.md, COLABORADORES.md, TERMOS-DE-USO.md e POLITICA-DE-PRIVACIDADE.md
// para apps/portal/content/; no desenvolvimento, valem os da raiz do repositório.
// Use só em componentes de servidor.
import { readFile } from "node:fs/promises";
import path from "node:path";

export type ProjectDoc =
  | "ROADMAP.md"
  | "DEVLOG.md"
  | "COLABORADORES.md"
  | "TERMOS-DE-USO.md"
  | "POLITICA-DE-PRIVACIDADE.md";

export async function readProjectDoc(name: ProjectDoc): Promise<string | null> {
  for (const dir of [path.join(process.cwd(), "content"), path.join(process.cwd(), "..", "..")]) {
    try {
      return await readFile(path.join(dir, name), "utf8");
    } catch {
      // tenta o próximo local
    }
  }
  return null;
}

/** Endereço do arquivo no GitHub, quando o repositório estiver configurado. */
export function docOnGithub(repoUrl: string | null, name: ProjectDoc): string | null {
  return repoUrl ? `${repoUrl.replace(/\/$/, "")}/blob/main/${name}` : null;
}
