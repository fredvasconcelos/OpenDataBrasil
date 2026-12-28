// Filtro "Pesquisa de origem" das Estatísticas (ADR-0058, DS 2.27). A pesquisa de cada
// indicador vem da L1 (coluna `survey`, gerada de configs/catalog/pesquisas.toml); o portal só
// filtra e conta, sem inferir pesquisa de nome de tabela ou de tema.
import type { CatalogIndex, Survey } from "./catalogLayers";
import { normalize } from "./themes";
import type { PortalIndex } from "./types";

/** Uma pesquisa do filtro, com o que ela publica na release. */
export interface SurveyEntry {
  survey: Survey;
  /** Posição em `nav.surveys` (valor da coluna `survey` da L1). */
  position: number;
  kpis: number;
  /** Temas principais (macrotemas) com ao menos um indicador da pesquisa. */
  groups: number;
}

/** Pesquisas do índice, da que publica mais indicadores para a que publica menos. */
export function surveyEntries(nav: PortalIndex | CatalogIndex, groupOfTheme: (themeId: string) => string | undefined): SurveyEntry[] {
  if (!("surveys" in nav) || !nav.surveys?.length || !nav.kpiSurvey) return [];
  const kpis = new Map<number, number>();
  const groups = new Map<number, Set<string>>();
  for (const theme of nav.themes) {
    const group = groupOfTheme(theme.theme_id) ?? theme.theme_id;
    for (const sub of theme.subthemes) {
      for (const kpi of sub.kpis) {
        const position = nav.kpiSurvey[kpi.kpi_id];
        if (position === undefined) continue;
        kpis.set(position, (kpis.get(position) ?? 0) + 1);
        if (!groups.has(position)) groups.set(position, new Set());
        groups.get(position)!.add(group);
      }
    }
  }
  const collator = new Intl.Collator("pt-BR", { sensitivity: "base" });
  return nav.surveys
    .map((survey, position) => ({ survey, position, kpis: kpis.get(position) ?? 0, groups: groups.get(position)?.size ?? 0 }))
    .filter((e) => e.kpis > 0)
    .sort((a, b) => b.kpis - a.kpis || collator.compare(a.survey.label, b.survey.label));
}

/**
 * Índice só com os indicadores da pesquisa (e os previstos dela, pelo nome do SIDRA). Subtemas
 * e temas que ficam vazios saem; os macrotemas continuam, e a grade descarta os sem tema.
 */
export function filterBySurvey<T extends PortalIndex | CatalogIndex>(nav: T, position: number | null): T {
  if (position === null || !("kpiSurvey" in nav) || !nav.kpiSurvey || !nav.surveys) return nav;
  const owner = nav.kpiSurvey;
  const names = new Set((nav.surveys[position]?.names ?? []).map(normalize));
  const themes = nav.themes
    .map((th) => ({
      ...th,
      subthemes: th.subthemes
        .map((s) => ({
          ...s,
          kpis: s.kpis.filter((k) => owner[k.kpi_id] === position),
          planned: s.planned.filter((p) => names.has(normalize(p.survey ?? ""))),
        }))
        .filter((s) => s.kpis.length || s.planned.length),
    }))
    .filter((th) => th.subthemes.length);
  return { ...nav, themes };
}
