// Catálogo em camadas fixo por release (ADR-0046, D8, etapa E1). Os arquivos são gerados na
// Fábrica (infrastructure/scripts/gerar_catalogo_camadas.py) e o portal só os serve em
// /catalogo/<release>/…, com cache imutável: a troca de release muda a URL.
//
// - L0 shell.json: temas e contagens (Início, Sobre);
// - L1 search.json: um registro por indicador, em colunas (busca, barra lateral do painel);
// - L2 themes/<id>.json: o que a prévia e o Sobre mostram de cada indicador.
// O detalhe completo (L3) continua em /kpis/{id}. Nada aqui calcula dado.

import type { KpiIndex, PortalIndex } from "./types";

export const CATALOG_SCHEMA = "odb-catalogo/1";
export const RELEASE_PATTERN = /^[0-9a-f-]{36}$/;
export const LAYER_FILE_PATTERN = /^(shell|search|manifest)\.json$|^themes\/[A-Za-z0-9_-]{1,80}\.json$/;

/** Resumo público do contador acumulado (ADR-0048). */
export interface Contador {
  linhas_processadas: number;
  texto: string;
  atualizado_em: string;
  bronze_bytes?: number;
  observacao?: string;
}

export interface ShellTheme {
  theme_id: string;
  label: string;
  kpis: number;
  planned: number;
  subthemes: number;
}

export interface CatalogShell {
  schema: string;
  release_id: string;
  generated_at: string;
  scope: string | null;
  counts: { kpis: number; planned: number; themes: number; subthemes: number; tables: number };
  themes: ShellTheme[];
  contador: Contador | null;
  macrothemes?: (Macrotheme & { kpis: number; planned: number })[];
}

type Columns<R> = { cols: string[]; rows: R[] };
type KpiRow = [kpi_id: string, label: string, subtheme: number, table: string, name: string | null, description: string | null, survey?: number];
type PlannedRow = [kpi_id: string, label: string, subtheme: number, table: string, survey: string, filters: string[], note: string | null];

/** Tema principal do portal (ADR-0050): agrupa os temas da carga, que viram subtemas. */
export interface Macrotheme {
  id: string;
  label: string;
  /** theme_id dos temas (assuntos) que o macrotema agrupa, na ordem do catálogo. */
  themes: string[];
}

/** Pesquisa ou sistema de origem dos indicadores (ADR-0058; configs/catalog/pesquisas.toml). */
export interface Survey {
  id: string;
  label: string;
  /** Sigla oficial ou complemento curto ("" quando não há). */
  short: string;
  institution: string;
  /** Compilação de indicadores de outras pesquisas (IDS, ODS). */
  compilation: boolean;
  /** Nomes do campo "Pesquisa" do SIDRA que a entrada reúne (família). */
  names: string[];
}

/**
 * Índice do portal com os macrotemas (vazio quando o catálogo não os define). `surveys` e
 * `kpiSurvey` (kpi_id → posição em `surveys`) só existem nas L1 geradas com a pesquisa.
 */
export type CatalogIndex = PortalIndex & { macrothemes: Macrotheme[]; surveys?: Survey[]; kpiSurvey?: Record<string, number> };

export interface CatalogSearch {
  schema: string;
  release_id: string;
  scope: string;
  dimension_order: string[];
  themes: { theme_id: string; label: string; filters: PortalIndex["themes"][number]["filters"] }[];
  macrothemes?: { id: string; label: string; themes: number[] }[];
  subthemes: { theme: number; subtheme_id: string; label: string }[];
  surveys?: Survey[];
  kpis: Columns<KpiRow>;
  planned: Columns<PlannedRow>;
}

export interface ThemeKpiDetail {
  unit: string | null;
  periods: string[];
  map_levels: string[];
  dimensions: (string | null)[];
  reference_url: string | null;
  license_id: string | null;
  caveats: number[];
}

export interface ThemeDetail {
  schema: string;
  release_id: string;
  theme_id: string;
  caveats: string[];
  kpis: Record<string, ThemeKpiDetail>;
}

/** O que a prévia (Início) e a linha do Sobre mostram de um indicador. */
export interface PreviewKpi {
  kpi_id: string;
  label: string;
  description: string;
  source_table_id: string;
  unit: string | null;
  periods: string[];
  map_levels: string[];
  dimensions: string[];
  reference_url: string | null;
  license_id: string | null;
  caveats: string[];
}

/** URL da camada. `version` (hash do manifesto) muda quando o catálogo é regenerado. */
export function layerPath(release: string, file: string, version?: string | null): string {
  return `/catalogo/${release}/${file}${version ? `?v=${encodeURIComponent(version)}` : ""}`;
}

/** Remonta o índice do portal (mesma forma de /portal/index) a partir da L1. */
export function toIndex(search: CatalogSearch): CatalogIndex {
  const themes: PortalIndex["themes"] = search.themes.map((th) => ({ ...th, subthemes: [] }));
  const subs = search.subthemes.map((s) => {
    const sub: PortalIndex["themes"][number]["subthemes"][number] = { subtheme_id: s.subtheme_id, label: s.label, kpis: [], planned: [] };
    themes[s.theme]?.subthemes.push(sub);
    return sub;
  });
  const surveyCol = search.surveys?.length ? search.kpis.cols.indexOf("survey") : -1;
  const kpiSurvey: Record<string, number> = {};
  for (const row of search.kpis.rows) {
    const [kpi_id, label, si, table, name, description] = row;
    subs[si]?.kpis.push({ kpi_id, label, name: name ?? label, description: description ?? label, source_table_id: table });
    const survey = surveyCol >= 0 ? row[surveyCol] : undefined;
    if (typeof survey === "number") kpiSurvey[kpi_id] = survey;
  }
  for (const [kpi_id, label, si, table, survey, filters, note] of search.planned.rows) {
    subs[si]?.planned.push({ kpi_id, label, source_table_id: table, survey, filters, note });
  }
  const macrothemes = (search.macrothemes ?? []).map((m) => ({
    id: m.id,
    label: m.label,
    themes: m.themes.map((i) => search.themes[i]?.theme_id).filter((x): x is string => Boolean(x)),
  }));
  const base = { release_id: search.release_id, scope: search.scope, dimension_order: search.dimension_order, themes, macrothemes };
  return surveyCol >= 0 ? { ...base, surveys: search.surveys, kpiSurvey } : base;
}

/** Junta o registro da L1 com o detalhe do tema (L2); sem detalhe, campos vazios. */
export function previewOf(kpi: KpiIndex, detail: ThemeDetail | null): PreviewKpi {
  const d = detail?.kpis[kpi.kpi_id];
  return {
    kpi_id: kpi.kpi_id,
    label: kpi.label,
    description: kpi.description === kpi.label ? "" : kpi.description,
    source_table_id: kpi.source_table_id,
    unit: d?.unit ?? null,
    periods: d?.periods ?? [],
    map_levels: d?.map_levels ?? [],
    dimensions: (d?.dimensions ?? []).filter((x): x is string => Boolean(x)),
    reference_url: d?.reference_url ?? null,
    license_id: d?.license_id ?? null,
    caveats: (d?.caveats ?? []).map((i) => detail?.caveats[i]).filter((x): x is string => Boolean(x)),
  };
}

const pending = new Map<string, Promise<unknown>>();

/** Baixa uma camada uma só vez por página; o navegador guarda o resto (cache imutável). */
export function fetchLayer<T>(release: string, file: string, version?: string | null): Promise<T> {
  if (!RELEASE_PATTERN.test(release) || !LAYER_FILE_PATTERN.test(file)) {
    return Promise.reject(new Error(`camada inválida: ${file}`));
  }
  const key = `${release}/${file}?${version ?? ""}`;
  let request = pending.get(key) as Promise<T> | undefined;
  if (!request) {
    request = fetch(layerPath(release, file, version)).then((r) => {
      if (!r.ok) throw new Error(`camada ${file}: ${r.status}`);
      return r.json() as Promise<T>;
    });
    request.catch(() => pending.delete(key));
    pending.set(key, request);
  }
  return request;
}
