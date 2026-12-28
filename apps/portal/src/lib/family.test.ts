import { describe, expect, it } from "vitest";
import { familyCrosses, familyDims } from "./state";

// ADR-0046, D6.2: só se cruzam recortes que uma mesma tabela da família publica.
const kpi = {
  family: {
    family_id: "Fabc",
    base_table_id: "4311",
    members: [
      { table_id: "4311", kpi_id: "sidra_t4311_v4319", options: ["idade", "situacao"] },
      { table_id: "4314", kpi_id: "sidra_t4314_v4319", options: ["instrucao", "situacao"] },
    ],
  },
};

describe("famílias de tabelas irmãs", () => {
  it("cruza só o que uma tabela publica junto", () => {
    expect(familyCrosses(kpi, ["instrucao", "situacao"])).toBe(true);
    expect(familyCrosses(kpi, ["idade", "instrucao"])).toBe(false);
    expect(familyCrosses({ family: null }, ["a", "b"])).toBe(true);
  });

  it("a primeira escolha manda e as que não cruzam saem da URL", () => {
    expect(familyDims(kpi, ["idade", "instrucao", "situacao"])).toEqual(["idade", "situacao"]);
  });
});

describe("universos (ADR-0054)", () => {
  it("aceita KPI fora do índice quando já foi resolvido", async () => {
    const { resolveKpiId, knownKpiIds } = await import("./state");
    const index = { themes: [{ subthemes: [{ kpis: [{ kpi_id: "amplo" }, { kpi_id: "outro" }] }] }] } as never;
    const kpi = { kpi_id: "amplo", universes: { options: [{ kpi_id: "amplo" }, { kpi_id: "indigenas" }] } } as never;
    expect(resolveKpiId(new URLSearchParams("kpi=indigenas"), index)).toBe("amplo");
    expect(resolveKpiId(new URLSearchParams("kpi=indigenas"), index, knownKpiIds(kpi))).toBe("indigenas");
  });
});
