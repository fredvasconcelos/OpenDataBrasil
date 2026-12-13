// Catálogo de temas e indicadores (Início, Sobre os dados e busca da barra lateral).
// Funções puras sobre o retorno de /navigation: nada aqui inventa dado; o que a API não
// traz aparece como "—" na tela. Os indicadores "em preparação" vêm de `planned` em cada
// subtema (panorama, ADR-0010): têm nome, tabela SIDRA e pesquisa, mas ainda não têm dados.

import { formatPeriod, parsePeriods } from "@/lib/period";
import { normalize } from "@/lib/themes";
import type { Kpi, KpiIndex, Navigation, PortalIndex, Subtheme, Theme } from "@/lib/types";

export interface CatalogKpi<T = Kpi> {
  kpi: T;
  theme: Pick<Theme, "theme_id" | "label">;
  themeLabel: string;
  subthemeLabel: string;
}

type CatalogTree<T> = { themes: (Pick<Theme, "theme_id" | "label"> & { subthemes: { label: string; kpis: T[] }[] })[] };

// Ordem do índice: alfabética em português (sem diferenciar acento e maiúscula; "2" antes de "10").
const collator = new Intl.Collator("pt-BR", { sensitivity: "base", numeric: true });

/** Compara rótulos na ordem do índice; o id desempata rótulos iguais, para a ordem ser estável. */
export function compareLabels(a: { label: string }, b: { label: string }, idA = "", idB = ""): number {
  return collator.compare(a.label.trim(), b.label.trim()) || idA.localeCompare(idB);
}

/**
 * Cópia do catálogo em ordem alfabética: temas, depois subtemas de cada tema, depois
 * indicadores (e previstos) de cada subtema. Não altera o original.
 */
export function sortCatalog<N extends Navigation | PortalIndex>(nav: N): N {
  const themes = nav.themes
    .map((th) => ({
      ...th,
      subthemes: th.subthemes
        .map((s) => ({
          ...s,
          kpis: [...s.kpis].sort((a, b) => compareLabels(a, b, a.kpi_id, b.kpi_id)),
          planned: [...s.planned].sort((a, b) => compareLabels(a, b, a.kpi_id, b.kpi_id)),
        }))
        .sort((a, b) => compareLabels(a, b, a.subtheme_id, b.subtheme_id)),
    }))
    .sort((a, b) => compareLabels(a, b, a.theme_id, b.theme_id));
  return { ...nav, themes } as N;
}

export function flatten<T extends Kpi | KpiIndex>(nav: CatalogTree<T>): CatalogKpi<T>[] {
  return nav.themes.flatMap((theme) =>
    theme.subthemes.flatMap((sub) => sub.kpis.map((kpi) => ({ kpi, theme, themeLabel: theme.label, subthemeLabel: sub.label }))),
  );
}

export type PlannedKpi = Subtheme["planned"][number];

export interface CatalogPlanned {
  planned: PlannedKpi;
  theme: Pick<Theme, "theme_id" | "label">;
  themeLabel: string;
  subthemeLabel: string;
}

export function flattenPlanned(nav: Navigation | PortalIndex): CatalogPlanned[] {
  return nav.themes.flatMap((theme) =>
    theme.subthemes.flatMap((sub) =>
      sub.planned.map((planned) => ({ planned, theme, themeLabel: theme.label, subthemeLabel: sub.label })),
    ),
  );
}

/** Onde a busca encontrou o termo (para o trecho destacado na barra lateral). */
export type MatchField = "label" | "theme" | "subtheme" | "table" | "description" | "name";

/**
 * Busca sem acentos e sem maiúsculas no nome do indicador, no tema, no subtema, na
 * descrição e pelo número da tabela da fonte (só dígitos, 2 ou mais). Devolve o primeiro
 * campo encontrado, na ordem de relevância, ou null.
 */
export function sourceTable(kpi: Kpi | KpiIndex): string {
  return "source" in kpi ? kpi.source.source_table_id : kpi.source_table_id;
}

export function matchKpi(item: CatalogKpi<Kpi | KpiIndex>, query: string): MatchField | null {
  const q = normalize(query);
  if (!q) return "label";
  const digits = q.replace(/\D/g, "");
  if (normalize(item.kpi.label).includes(q)) return "label";
  if (normalize(item.themeLabel).includes(q)) return "theme";
  if (normalize(item.subthemeLabel).includes(q)) return "subtheme";
  if (digits.length > 1 && digits === q.replace(/\s|tabela/g, "") && sourceTable(item.kpi) === digits) return "table";
  if (normalize(item.kpi.name).includes(q)) return "name";
  if (normalize(item.kpi.description).includes(q)) return "description";
  return null;
}

/** Busca nos indicadores em preparação: nome, tema, subtema e número da tabela. */
export function matchPlanned(item: CatalogPlanned, query: string): MatchField | null {
  const q = normalize(query);
  if (!q) return "label";
  const digits = q.replace(/\D/g, "");
  if (normalize(item.planned.label).includes(q)) return "label";
  if (normalize(item.themeLabel).includes(q)) return "theme";
  if (normalize(item.subthemeLabel).includes(q)) return "subtheme";
  if (digits.length > 1 && digits === q.replace(/\s|tabela/g, "") && item.planned.source_table_id === digits) return "table";
  return null;
}

/** Partes de um texto com o termo marcado (para <mark>), ignorando acentos. */
export function highlight(text: string, query: string): { text: string; hit: boolean }[] {
  const q = normalize(query);
  if (!q) return [{ text, hit: false }];
  // normalize() preserva o comprimento quando só remove diacríticos combinantes de letras latinas.
  const base = text.normalize("NFD").replace(/\p{Diacritic}/gu, "").toLowerCase();
  if (base.length !== text.length) return [{ text, hit: false }];
  const out: { text: string; hit: boolean }[] = [];
  let i = 0;
  let at = base.indexOf(q);
  while (at >= 0) {
    if (at > i) out.push({ text: text.slice(i, at), hit: false });
    out.push({ text: text.slice(at, at + q.length), hit: true });
    i = at + q.length;
    at = base.indexOf(q, i);
  }
  if (i < text.length) out.push({ text: text.slice(i), hit: false });
  return out;
}

/** Trecho curto em volta do termo (descrição), como na busca da barra lateral. */
export function snippet(text: string, query: string, before = 28, after = 40): string {
  const base = normalize(text);
  const at = base.indexOf(normalize(query));
  if (at < 0) return text.slice(0, before + after);
  const start = Math.max(0, at - before);
  const end = Math.min(text.length, at + query.trim().length + after);
  return `${start > 0 ? "…" : ""}${text.slice(start, end)}${end < text.length ? "…" : ""}`;
}

/** "2001–2026 (22)", "mar 2020–dez 2024 (58)", "2022" ou "—". */
export function periodRange(periods: readonly string[]): string {
  if (!periods.length) return "—";
  const parsed = parsePeriods(periods);
  const list = parsed ? parsed.map((p) => formatPeriod(p)) : [...periods].sort();
  if (list.length === 1) return list[0] as string;
  return `${list[0]}–${list[list.length - 1]} (${list.length})`;
}

/** Dimensão principal (1ª) e as demais, como no catálogo (ADR-0010). */
export function dimensionsText(kpi: Kpi): { main: string | null; others: string | null } {
  const [first, ...rest] = kpi.dimensions;
  return { main: first?.label ?? null, others: rest.length ? rest.map((d) => d.label).join("; ") : null };
}

export const plural = (n: number, one: string, many: string) => `${n.toLocaleString("pt-BR")} ${n === 1 ? one : many}`;
