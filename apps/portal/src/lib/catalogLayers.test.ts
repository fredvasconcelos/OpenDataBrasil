import { describe, expect, it } from "vitest";

import { type CatalogSearch, type ThemeDetail, LAYER_FILE_PATTERN, previewOf, toIndex } from "./catalogLayers";

const search: CatalogSearch = {
  schema: "odb-catalogo/1",
  release_id: "062868ba-5742-4dc9-b21f-0450489de24e",
  scope: "demografia",
  dimension_order: ["c2"],
  themes: [{ theme_id: "populacao", label: "População", filters: [] }],
  subthemes: [{ theme: 0, subtheme_id: "t1", label: "Tabela 1" }],
  kpis: {
    cols: ["kpi_id", "label", "subtheme", "table", "name", "description"],
    rows: [
      ["k1", "População", 0, "9606", null, null],
      ["k2", "Homens", 0, "9606", null, "Pessoas do sexo masculino"],
    ],
  },
  planned: { cols: ["kpi_id", "label", "subtheme", "table", "survey", "filters", "note"], rows: [["p1", "Futuro", 0, "1", "PNS", [], null]] },
};

describe("catálogo em camadas (ADR-0046, E1)", () => {
  it("remonta o índice do portal a partir da L1", () => {
    const index = toIndex(search);
    expect(index.release_id).toBe(search.release_id);
    expect(index.dimension_order).toEqual(["c2"]);
    const sub = index.themes[0]!.subthemes[0]!;
    expect(sub.kpis).toEqual([
      { kpi_id: "k1", label: "População", name: "População", description: "População", source_table_id: "9606" },
      { kpi_id: "k2", label: "Homens", name: "Homens", description: "Pessoas do sexo masculino", source_table_id: "9606" },
    ]);
    expect(sub.planned[0]).toMatchObject({ kpi_id: "p1", survey: "PNS", note: null });
  });

  it("junta L1 e L2 na prévia; sem L2, os metadados ficam vazios", () => {
    const kpi = toIndex(search).themes[0]!.subthemes[0]!.kpis[1]!;
    const detail: ThemeDetail = {
      schema: "odb-catalogo/1",
      release_id: search.release_id,
      theme_id: "populacao",
      caveats: ["Nota A"],
      kpis: { k2: { unit: "Pessoas", periods: ["2022"], map_levels: ["uf"], dimensions: ["Sexo", null], reference_url: "https://x", license_id: "l", caveats: [0] } },
    };
    expect(previewOf(kpi, detail)).toMatchObject({ unit: "Pessoas", dimensions: ["Sexo"], caveats: ["Nota A"], description: "Pessoas do sexo masculino" });
    expect(previewOf(kpi, null)).toMatchObject({ unit: null, dimensions: [], caveats: [] });
  });

  it("só aceita os nomes de arquivo das camadas", () => {
    for (const ok of ["shell.json", "search.json", "manifest.json", "themes/saude.json"]) expect(LAYER_FILE_PATTERN.test(ok)).toBe(true);
    for (const bad of ["../x.json", "themes/../shell.json", "themes/a/b.json", "outro.json"]) expect(LAYER_FILE_PATTERN.test(bad)).toBe(false);
  });
});
