// Instituições com dados no catálogo, para a Início (ADR-0049). /datasets é grande no acervo
// integral (milhares de conjuntos), então o agrupamento fica em memória por 10 minutos.
// Use só em componentes de servidor.
import { api } from "./api";
import { groupInstitutions, type InstitutionSources } from "./sources";

const TTL_MS = 10 * 60 * 1000;
let memo: { at: number; data: InstitutionSources[] } | null = null;

export async function cachedInstitutions(): Promise<InstitutionSources[]> {
  if (memo && Date.now() - memo.at < TTL_MS) return memo.data;
  try {
    const [sources, datasets] = await Promise.all([api.sources(), api.datasets()]);
    memo = { at: Date.now(), data: groupInstitutions(sources, datasets) };
    return memo.data;
  } catch {
    return memo?.data ?? [];
  }
}
