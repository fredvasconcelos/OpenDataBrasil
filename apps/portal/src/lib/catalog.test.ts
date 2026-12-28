import { describe, expect, it } from "vitest";

import { compareLabels, dimensionsText, flatten, highlight, matchKpi, periodRange, sortCatalog } from "./catalog";
import { THEME_ICONS, themeVisual } from "./themes";
import { navFixture } from "./fixtures";
import type { Navigation } from "./types";

describe("catálogo", () => {
  const items = flatten(navFixture);

  it("acha pelo nome, pelo tema e pelo número da tabela, sem acentos", () => {
    const pop = items.find((i) => i.kpi.kpi_id === "populacao_estimada")!;
    expect(matchKpi(pop, "POPULACAO")).toBe("label");
    expect(matchKpi(pop, "demografia")).toBe("theme");
    expect(matchKpi(pop, "6579")).toBe("table");
    expect(matchKpi(pop, "tabela 6579")).toBe("table");
    expect(matchKpi(pop, "fundo de participacao")).toBe("description");
    expect(matchKpi(pop, "ipca")).toBeNull();
  });

  it("marca o termo preservando os acentos do texto", () => {
    expect(highlight("População estimada", "popula")).toEqual([
      { text: "Popula", hit: true },
      { text: "ção estimada", hit: false },
    ]);
  });

  it("resume os períodos e as dimensões", () => {
    expect(periodRange(["2001", "2002", "2026"])).toBe("2001–2026 (3)");
    expect(periodRange([])).toBe("—");
    const censo = items.find((i) => i.kpi.kpi_id === "populacao_residente")!.kpi;
    expect(dimensionsText(censo)).toEqual({ main: "Cor ou raça", others: "Sexo" });
  });

  it("dá ícone e família de cor pelo rótulo do tema; desconhecido usa o genérico", () => {
    expect(themeVisual({ label: "Saúde" })).toEqual({ family: "magenta", icon: "saude" });
    expect(themeVisual({ label: "POPULAÇÃO E DEMOGRAFIA" })).toEqual({ family: "azul", icon: "pessoas" });
    expect(themeVisual({ label: "Tema novo" })).toEqual({ family: "cinza", icon: "generico" });
  });

  it("dá ícone próprio aos assuntos, com a cor do macrotema", () => {
    expect(themeVisual({ theme_id: "pecuaria", label: "Pecuária" })).toEqual({ family: "verde", icon: "cow" });
    expect(themeVisual({ theme_id: "deficiencia", label: "Deficiência" })).toEqual({ family: "magenta", icon: "universalAccess" });
    expect(themeVisual({ theme_id: "construcao_civil", label: "Construção civil" })).toEqual({ family: "laranja", icon: "construcao" });
    expect(themeVisual({ theme_id: "sidra_domicilios", label: "Domicílios" })).toEqual({ family: "azul", icon: "casa" });
    expect(themeVisual({ theme_id: "obitos", label: "Óbitos" })).toEqual({ family: "roxo", icon: "deceased" });
    expect(THEME_ICONS.deceased.minY).toBe(-960);
    // O macrotema continua com o próprio ícone quando o id coincide com um assunto.
    expect(themeVisual({ theme_id: "saude", label: "Saúde" })).toEqual({ family: "magenta", icon: "saude" });
  });

  it("ordena o índice: temas, subtemas e indicadores em ordem alfabética, sem mexer no original", () => {
    const base = navFixture.themes[0]!;
    const sub = base.subthemes[0]!;
    const kpi = sub.kpis[0]!;
    const nav: Navigation = {
      ...navFixture,
      themes: [
        { ...base, theme_id: "z", label: "Saúde", subthemes: [] },
        {
          ...base,
          theme_id: "a",
          label: "Abate de animais",
          subthemes: [
            { ...sub, subtheme_id: "s2", label: "Óbitos", planned: [], kpis: [{ ...kpi, kpi_id: "k10", label: "Tabela 10" }, { ...kpi, kpi_id: "k2", label: "tabela 2" }] },
            { ...sub, subtheme_id: "s1", label: "Nascimentos", planned: [], kpis: [] },
          ],
        },
        { ...base, theme_id: "e", label: "Educação", subthemes: [] },
      ],
    };
    const sorted = sortCatalog(nav);
    expect(sorted.themes.map((t) => t.label)).toEqual(["Abate de animais", "Educação", "Saúde"]);
    expect(sorted.themes[0]!.subthemes.map((s) => s.label)).toEqual(["Nascimentos", "Óbitos"]);
    expect(sorted.themes[0]!.subthemes[1]!.kpis.map((k) => k.kpi_id)).toEqual(["k2", "k10"]);
    expect(nav.themes[0]!.label).toBe("Saúde");
    // Rótulos iguais: o id desempata, para a ordem não variar entre aberturas.
    expect(compareLabels({ label: "Comércio" }, { label: "comercio " }, "sidra_comercio", "comercio")).toBeGreaterThan(0);
  });
});
