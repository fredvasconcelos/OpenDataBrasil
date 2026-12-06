// Leitura do catálogo em camadas no servidor do portal (ADR-0046, E1). Os arquivos ficam em
// ODB_CATALOG_DIR/<release>/, gerados na Fábrica; o portal só lê. Use apenas em componentes
// de servidor e rotas.
import { createHash } from "node:crypto";
import { readFile, stat } from "node:fs/promises";
import path from "node:path";

import { type CatalogSearch, type CatalogShell, LAYER_FILE_PATTERN, RELEASE_PATTERN } from "./catalogLayers";

const cache = new Map<string, unknown>();

export function catalogDir(): string {
  return process.env.ODB_CATALOG_DIR ?? "/catalogo";
}

/** Caminho físico de uma camada, ou null se o release ou o arquivo não forem válidos. */
export function layerFile(release: string, file: string): string | null {
  if (!RELEASE_PATTERN.test(release) || !LAYER_FILE_PATTERN.test(file)) return null;
  return path.join(catalogDir(), release, ...file.split("/"));
}

/** Lê e guarda em memória; a chave inclui a data do arquivo, então uma regeneração vale na hora. */
export async function readLayer<T>(release: string, file: string): Promise<T | null> {
  const where = layerFile(release, file);
  if (!where) return null;
  try {
    const key = `${where}@${(await stat(where)).mtimeMs}`;
    if (cache.has(key)) return cache.get(key) as T;
    const data = JSON.parse(await readFile(where, "utf8")) as T;
    cache.set(key, data);
    return data;
  } catch {
    return null;
  }
}

/** Release vigente segundo a API (cache curto: o release muda raramente). */
export async function currentRelease(): Promise<string | null> {
  const internal = (process.env.ODB_API_INTERNAL_URL ?? "http://localhost:8000").replace(/\/$/, "");
  try {
    const response = await fetch(`${internal}/api/v1/release`, { next: { revalidate: 60 }, headers: { Accept: "application/json" } });
    if (!response.ok) return null;
    const body = (await response.json()) as { release_id?: string };
    return body.release_id && RELEASE_PATTERN.test(body.release_id) ? body.release_id : null;
  } catch {
    return null;
  }
}

/** Versão do catálogo do release: hash do manifesto, que muda a cada nova geração. */
export async function catalogVersion(release: string | null): Promise<string | null> {
  const where = release ? layerFile(release, "manifest.json") : null;
  if (!where) return null;
  try {
    return createHash("sha256").update(await readFile(where)).digest("hex").slice(0, 12);
  } catch {
    return null;
  }
}

export async function loadShell(): Promise<CatalogShell | null> {
  const release = await currentRelease();
  return release ? readLayer<CatalogShell>(release, "shell.json") : null;
}

/** Primeiro indicador do catálogo (painel sem ?kpi=), lido da L1 no disco. */
export async function firstKpiId(release: string): Promise<string | null> {
  const search = await readLayer<CatalogSearch>(release, "search.json");
  return search?.kpis.rows[0]?.[0] ?? null;
}
