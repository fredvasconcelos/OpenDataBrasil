import { describe, expect, it } from "vitest";

import { type CatalogIndex, type CatalogSearch, type Survey, toIndex } from "./catalogLayers";
import { filterBySurvey, surveyEntries } from "./surveys";

const survey = (id: string, label: string, names: string[], compilation = false): Survey => ({ id, label, short: "", institution: "IBGE", compilation, names });

const search: CatalogSearch = {
  schema: "odb-catalogo/1",
  release_id: "062868ba-5742-4dc9-b21f-0450489de24e",
  scope: "demografia",
  dimension_order: [],
  themes: [
    { theme_id: "pop", label: "População", filters: [] },
    { theme_id: "saude", label: "Saúde", filters: [] },
  ],
  macrothemes: [
    { id: "populacao", label: "População e demografia", themes: [0] },
    { id: "saude", label: "Saúde", themes: [1] },
  ],
  subthemes: [
    { theme: 0, subtheme_id: "t1", label: "Tabela 1" },
    { theme: 1, subtheme_id: "t2", label: "Tabela 2" },
  ],
  surveys: [survey("censo", "Censo Demográfico", ["Censo Demográfico"]), survey("pns", "Pesquisa Nacional de Saúde", ["Pesquisa Nacional de Saúde"])],
  kpis: {
    cols: ["kpi_id", "label", "subtheme", "table", "name", "description", "survey"],
    rows: [
      ["k1", "População", 0, "9514", null, null, 0],
      ["k2", "Pessoas com deficiência", 1, "9324", null, null, 0],
      ["k3", "Doença crônica", 1, "7972", null, null, 1],
    ],
  },
  planned: {
    cols: ["kpi_id", "label", "subtheme", "table", "survey", "filters", "note"],
    rows: [["p1", "Futuro da PNS", 1, "1", "Pesquisa Nacional de Saúde", [], null]],
  },
};

describe("pesquisa de origem (ADR-0058)", () => {
  it("lê a coluna survey da L1; sem ela, o índice não traz pesquisas", () => {
    const index = toIndex(search);
    expect(index.surveys?.map((s) => s.id)).toEqual(["censo", "pns"]);
    expect(index.kpiSurvey).toEqual({ k1: 0, k2: 0, k3: 1 });
    const old = toIndex({ ...search, surveys: undefined, kpis: { cols: search.kpis.cols.slice(0, 6), rows: search.kpis.rows.map((r) => r.slice(0, 6) as never) } });
    expect(old.surveys).toBeUndefined();
    expect(surveyEntries(old, () => undefined)).toEqual([]);
  });

  it("conta indicadores e temas principais por pesquisa, da maior para a menor", () => {
    const index = toIndex(search);
    const group = new Map([["pop", "populacao"], ["saude", "saude"]]);
    const entries = surveyEntries(index, (id) => group.get(id));
    expect(entries.map((e) => [e.survey.id, e.kpis, e.groups])).toEqual([
      ["censo", 2, 2],
      ["pns", 1, 1],
    ]);
  });

  it("filtra o índice pela pesquisa, com os previstos dela, e tira o que fica vazio", () => {
    const index: CatalogIndex = toIndex(search);
    const pns = filterBySurvey(index, 1);
    expect(pns.themes.map((t) => t.theme_id)).toEqual(["saude"]);
    expect(pns.themes[0]!.subthemes[0]!.kpis.map((k) => k.kpi_id)).toEqual(["k3"]);
    expect(pns.themes[0]!.subthemes[0]!.planned.map((p) => p.kpi_id)).toEqual(["p1"]);
    const censo = filterBySurvey(index, 0);
    expect(censo.themes.flatMap((t) => t.subthemes.flatMap((s) => s.planned))).toEqual([]);
    expect(filterBySurvey(index, null)).toBe(index);
  });
});
