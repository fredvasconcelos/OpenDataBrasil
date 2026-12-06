import { describe, expect, it } from "vitest";

import { accessDate, rankOf, shareOf, sourceTableText } from "./summary";

// Censo 2022, população residente por Grande Região (IBGE, tabela SIDRA 9606).
const regions = [
  { geography_key: "regiao:1", value: 17354884, status: "valid" },
  { geography_key: "regiao:2", value: 54658515, status: "valid" },
  { geography_key: "regiao:3", value: 84840113, status: "valid" },
  { geography_key: "regiao:4", value: 29937706, status: "valid" },
  { geography_key: "regiao:5", value: 16289538, status: "valid" },
];
const additive = { additivity: "additive", measure: "total" };

describe("cartão-resumo do território", () => {
  it("posição do maior para o menor, com empates dividindo a posição", () => {
    expect(rankOf("regiao:3", regions)).toEqual({ position: 1, total: 5 });
    expect(rankOf("regiao:5", regions)).toEqual({ position: 5, total: 5 });
    const tie = [...regions, { geography_key: "x", value: 84840113, status: "valid" }];
    expect(rankOf("x", tie)).toEqual({ position: 1, total: 6 });
    // Sem valor, nem o próprio território nem os ausentes entram no ranking.
    const missing = [...regions, { geography_key: "y", value: null, status: "suppressed" }];
    expect(rankOf("y", missing)).toBeNull();
    expect(rankOf("regiao:5", missing)).toEqual({ position: 5, total: 5 });
    expect(rankOf("regiao:3", regions.slice(2, 3))).toBeNull();
  });

  it("participação só com soma completa de indicador aditivo", () => {
    expect(shareOf("regiao:3", regions, additive)).toBeCloseTo(0.41777, 4);
    expect(shareOf("regiao:3", regions, { additivity: "non_additive", measure: "total" })).toBeNull();
    expect(shareOf("regiao:3", regions, { additivity: "additive", measure: "share" })).toBeNull();
    const suppressed = regions.map((r, i) => (i === 0 ? { ...r, value: null, status: "suppressed" } : r));
    expect(shareOf("regiao:3", suppressed, additive)).toBeNull();
    const partial = regions.map((r, i) => (i === 0 ? { ...r, status: "partial_sum" } : r));
    expect(shareOf("regiao:3", partial, additive)).toBeNull();
    const negative = regions.map((r, i) => (i === 0 ? { ...r, value: -1 } : r));
    expect(shareOf("regiao:3", negative, additive)).toBeNull();
  });

  it("citação: tabela da fonte e data de acesso em Brasília", () => {
    expect(sourceTableText({ system: "SIDRA", institution: "IBGE", source_table_id: "9606" })).toBe("tabela SIDRA 9606");
    expect(sourceTableText({ system: null, institution: "MJSP", source_table_id: "SINESP-VDE" })).toBe("SINESP-VDE");
    // 02:00 UTC de 07/12 ainda é 06/12 em Brasília.
    expect(accessDate(new Date("2026-12-07T02:00:00Z"))).toBe("06/12/2026");
  });
});
