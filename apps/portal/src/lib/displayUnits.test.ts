import { readFileSync } from "node:fs";
import path from "node:path";

import { describe, expect, it } from "vitest";

import { axisScale, axisTitle, formatPublished, formatScaled, isConverted, nounAfter, scaleValue, tableScale, unitDisplay } from "./displayUnits";
import table from "./unidades.json";

// ADR-0047, D10: os limites da D3, os 7 casos da D4 e a tabela de unidades (D2).
const people = unitDisplay("Pessoas");
const milPeople = unitDisplay("Mil pessoas");
const milReais = unitDisplay("Mil Reais");

describe("tabela de unidades (D2)", () => {
  it("a cópia do portal confere com configs/catalog/unidades.toml", () => {
    const toml = readFileSync(path.join(process.cwd(), "..", "..", "configs", "catalog", "unidades.toml"), "utf8");
    const blocks = toml.split("[[unidades]]").slice(1);
    const abbreviating = blocks.filter((b) => /^abreviar = true/m.test(b));
    expect(Object.keys(table.unidades).length).toBe(abbreviating.length);
    for (const block of abbreviating) {
      const unit = JSON.parse(/^publicada = (.+)$/m.exec(block)?.[1] ?? '""') as string;
      const factor = Number(/^fator = (\d+)$/m.exec(block)?.[1]);
      expect((table.unidades as Record<string, { fator: number }>)[unit]?.fator, unit).toBe(factor);
    }
  });

  it("unidade que nunca abrevia ou sem entrada fica como a fonte publicou", () => {
    expect(unitDisplay("%")).toBeNull();
    expect(unitDisplay("Milímetros de mercúrio")).toBeNull();
    expect(unitDisplay("Óbitos por 100.000 habitantes")).toBeNull();
    expect(unitDisplay("Unidade inventada")).toBeNull();
    expect(unitDisplay("Gigagramas")).toBeNull();
    expect(milPeople?.factor).toBe(1000);
  });
});

describe("valor literal da fonte sem escala", () => {
  it("preserva valores grandes e até treze casas sem transformar pequeno em zero", () => {
    expect(formatPublished(1_574_562)).toBe("1.574.562");
    expect(formatPublished(-739_671)).toBe("-739.671");
    expect(formatPublished(0.0000000000001)).toBe("0,0000000000001");
    expect(formatPublished(12.4086331)).toBe("12,4086331");
  });

  it("distingue zero, sigilo, ausência e parcialidade", () => {
    expect(formatPublished(0, "true_zero")).toBe("0");
    expect(formatPublished(null, "suppressed")).toBe("X (sigilo)");
    expect(formatPublished(null, "not_available")).toBe("…");
    expect(formatPublished(1_574_562, "partial_sum")).toBe("1.574.562 (parcial)");
  });
});

describe("regra de exibição (D3)", () => {
  it("abaixo de 10.000 fica por extenso; a partir daí, abrevia", () => {
    expect(scaleValue(9_999, people!)).toBe("9.999");
    expect(scaleValue(10_000, people!)).toBe("10 mil");
    expect(scaleValue(999_950, people!)).toBe("1 milhão");
  });

  it("concordância: 1 milhão, 1,5 milhão, 2 milhões; mil não varia", () => {
    expect(scaleValue(1_000_000, people!)).toBe("1 milhão");
    expect(scaleValue(1_500_000, people!)).toBe("1,5 milhão");
    expect(scaleValue(2_000_000, people!)).toBe("2 milhões");
    expect(scaleValue(2_000, milPeople!)).toBe("2 milhões");
    expect(scaleValue(250_000, people!)).toBe("250 mil");
  });

  it("aplica o fator da unidade e nunca mostra mais precisão do que a fonte", () => {
    expect(scaleValue(2_615, milPeople!)).toBe("2,62 milhões");
    expect(scaleValue(12, milPeople!)).toBe("12 mil");
    expect(scaleValue(2.5, milPeople!)).toBe("2.500");
    const fruits = unitDisplay("Mil frutos")!;
    expect(scaleValue(12, fruits)).toBe("12 mil");
    expect(nounAfter("12 mil", fruits)).toBe("frutos");
  });

  it("moeda leva o símbolo antes do valor", () => {
    expect(scaleValue(1_234_567, milReais!)).toBe("R$ 1,23 bilhão");
    expect(scaleValue(-56_752, milReais!)).toBe("R$ -56,8 milhões");
  });

  it("ausente nunca vira zero e o período parcial é avisado", () => {
    expect(formatScaled(null, "suppressed", people!)).toBe("X (sigilo)");
    expect(formatScaled(2_000, "partial_period", milPeople!)).toMatch(/^2 milhões \(/);
  });

  it("o substantivo aparece uma vez, com 'de' depois de milhão", () => {
    expect(nounAfter("2 milhões", milPeople!)).toBe("de pessoas");
    expect(nounAfter("250 mil", people!)).toBe("pessoas");
    expect(nounAfter("R$ 1,2 bilhão", milReais!)).toBe("");
    expect(isConverted(5, milPeople!)).toBe(true);
    expect(isConverted(5_000, people!)).toBe(false);
  });
});

describe("escala única do eixo e da legenda (D4)", () => {
  const labels = (reals: number[]) => {
    const axis = axisScale(reals);
    return { name: axis.name, labels: reals.map(axis.format) };
  };

  it("0 a 200 milhões de pessoas: milhões", () => {
    expect(labels([0, 50e6, 100e6, 150e6, 200e6])).toEqual({ name: "milhões", labels: ["0", "50", "100", "150", "200"] });
  });
  it("R$ 0 a 2 trilhões: trilhões com uma casa", () => {
    expect(labels([0, 0.5e12, 1e12, 1.5e12, 2e12])).toEqual({ name: "trilhões", labels: ["0,0", "0,5", "1,0", "1,5", "2,0"] });
  });
  it("R$ 1,20 a 1,35 bilhão: milhões, para evitar 2 casas", () => {
    expect(labels([1.2e9, 1.25e9, 1.3e9, 1.35e9])).toEqual({ name: "milhões", labels: ["1.200", "1.250", "1.300", "1.350"] });
  });
  it("800 mil a 1,1 milhão: milhões, sem mudar de escala no meio", () => {
    expect(labels([0.8e6, 0.9e6, 1e6, 1.1e6])).toEqual({ name: "milhões", labels: ["0,8", "0,9", "1,0", "1,1"] });
  });
  it("0 a 8.000 pessoas: sem escala", () => {
    expect(labels([0, 2000, 4000, 6000, 8000])).toEqual({ name: null, labels: ["0", "2.000", "4.000", "6.000", "8.000"] });
  });
  it("R$ −2 a +2 bilhões: bilhões", () => {
    expect(labels([-2e9, -1e9, 0, 1e9, 2e9])).toEqual({ name: "bilhões", labels: ["-2", "-1", "0", "1", "2"] });
  });
  it("0 a 1 trilhão: bilhões, para evitar 0,25 trilhão", () => {
    expect(labels([0, 250e9, 500e9, 750e9, 1e12])).toEqual({ name: "bilhões", labels: ["0", "250", "500", "750", "1.000"] });
  });
  it("o título leva a escala uma vez", () => {
    expect(axisTitle(milPeople!, axisScale([0, 20e6]))).toBe("Pessoas (milhões)");
    expect(axisTitle(milReais!, axisScale([0, 2e9]))).toBe("R$ (bilhões)");
    expect(axisTitle(people!, axisScale([0, 8000]))).toBe("Pessoas");
  });
});

describe("tabela (D5, D6)", () => {
  it("escala da mediana, casas pela regra e cabeçalho com a escala", () => {
    const table = tableScale([2_615, 18_000, 45_000, null, 0], milPeople!);
    expect(table.label).toBe("pessoas (milhões)");
    expect(table.decimals).toBe(1);
    expect(table.format(2_615)).toBe("2,6");
    expect(table.format(45_000)).toBe("45,0");
    expect(table.full(2_615)).toBe("2.615 mil pessoas");
  });

  it("valor que arredonda para zero aparece como '< 0,1', nunca '0'", () => {
    const table = tableScale([45_000, 18_000, 1], milPeople!);
    expect(table.format(1)).toBe("< 0,1");
    expect(table.format(0)).toBe("0,0");
  });

  it("abaixo de 10.000 fica sem escala e sem casas que a fonte não tem", () => {
    const table = tableScale([523, 812, 90], people!);
    expect(table.label).toBe("pessoas");
    expect(table.format(812)).toBe("812");
  });

  it("moeda: R$ (bilhões)", () => {
    expect(tableScale([1_234_567, 2_000_000], milReais!).label).toBe("R$ (bilhões)");
  });
});

describe("Valores completos na URL (D5)", () => {
  it("lê e grava ?valores=completos, e some quando desligado", async () => {
    const { readState, writeState } = await import("./state");
    const { navFixture } = await import("./fixtures");
    const on = readState(new URLSearchParams("valores=completos"), navFixture);
    expect(on.fullValues).toBe(true);
    expect(writeState(on)).toContain("valores=completos");
    const off = readState(new URLSearchParams(""), navFixture);
    expect(off.fullValues).toBeUndefined();
    expect(writeState(off)).not.toContain("valores");
  });
});
