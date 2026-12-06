import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { afterEach, describe, expect, it, vi } from "vitest";

import messages from "../../messages/pt-BR.json";
import { unitDisplay } from "../lib/displayUnits";
import type { Kpi } from "../lib/types";
import { KpiInfo } from "./KpiInfo";
import { TerritorySummary } from "./TerritorySummary";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const wrap = (ui: React.ReactNode) =>
  render(
    <NextIntlClientProvider locale="pt-BR" messages={messages} timeZone="America/Sao_Paulo">
      {ui}
    </NextIntlClientProvider>,
  );

globalThis.matchMedia ??= ((query: string) => ({
  matches: false,
  media: query,
  addEventListener: () => undefined,
  removeEventListener: () => undefined,
})) as unknown as typeof matchMedia;

// Censo 2022 por Grande Região (IBGE, tabela SIDRA 9606), em pessoas.
const kpi = {
  kpi_id: "populacao_residente",
  label: "População",
  description: "",
  unit: "Pessoas",
  additivity: "additive",
  periods: ["2022"],
  caveats: [],
  source: {
    dataset_id: "d", source_table_id: "9606", source_variable_id: "93", source_variable_name: null,
    reference_url: "https://sidra.ibge.gov.br/tabela/9606", license_id: "ibge-reuso-com-citacao",
    institution: "IBGE", system: "SIDRA", tables: [],
  },
} as unknown as Kpi;
const values = [
  { geography_key: "regiao:1", name: "Norte", value: 17354884, status: "valid" },
  { geography_key: "regiao:2", name: "Nordeste", value: 54658515, status: "valid" },
  { geography_key: "regiao:3", name: "Sudeste", value: 84840113, status: "valid" },
  { geography_key: "regiao:4", name: "Sul", value: 29937706, status: "valid" },
  { geography_key: "regiao:5", name: "Centro-Oeste", value: 16289538, status: "valid" },
];
const RELEASE = "f1b77232-0000-0000-0000-000000000000";

const summary = (over: Partial<Parameters<typeof TerritorySummary>[0]> = {}) =>
  wrap(
    <TerritorySummary
      kpi={kpi}
      picked={values[2]!}
      values={values}
      measure="total"
      periodLabel="2022"
      valueDisplay={unitDisplay("Pessoas")}
      releaseId={RELEASE}
      {...over}
    />,
  );

describe("TerritorySummary", () => {
  it("valor na escala de exibição, posição, participação calculada e uma só marca de nome", () => {
    const { container } = summary();
    const card = screen.getByRole("region", { name: "Resumo de Sudeste" });
    expect(card.querySelectorAll("strong")).toHaveLength(1);
    expect(container.querySelector(".picked-value")?.textContent).toBe("84,8 milhões de pessoas");
    expect(card.textContent).toContain("1 de 5");
    expect(card.textContent).toContain("41,8%");
    expect(card.textContent).toContain("calculada pelo portal");
  });

  it("sem participação quando a soma não vale (indicador não aditivo ou valor em sigilo)", () => {
    summary({ kpi: { ...kpi, additivity: "non_additive" } as Kpi });
    expect(screen.queryByText("Participação")).toBeNull();
    cleanup();
    summary({ values: values.map((v, i) => (i === 0 ? { ...v, value: null, status: "suppressed" } : v)) });
    expect(screen.queryByText("Participação")).toBeNull();
    expect(screen.getByText("1 de 4")).toBeTruthy();
  });

  it("unidade com fator mostra também o valor publicado", () => {
    const thousands = values.map((v) => ({ ...v, value: Math.round((v.value as number) / 1000) }));
    const { container } = summary({
      kpi: { ...kpi, unit: "Mil pessoas" } as Kpi,
      values: thousands,
      picked: thousands[2]!,
      valueDisplay: unitDisplay("Mil pessoas"),
    });
    expect(container.querySelector(".picked-sub")?.textContent).toContain("valor publicado: 84.840 mil pessoas");
  });

  it("copia a citação com o dado, a fonte, a versão dos dados e o link", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal("navigator", { ...navigator, clipboard: { writeText } });
    summary();
    fireEvent.click(screen.getByRole("button", { name: "Copiar citação" }));
    await waitFor(() => expect(screen.getByRole("status").textContent).toBe("Citação copiada"));
    const text = writeText.mock.calls[0]?.[0] as string;
    expect(text).toMatch(/^Sudeste, 2022: 84\.840\.113 pessoas\. IBGE\. População, tabela SIDRA 9606\. Open Data Brasil, versão dos dados f1b77232\. Acesso em \d{2}\/\d{2}\/\d{4}\. Disponível em: http/);
  });

  it("sem área de transferência, mostra o texto para selecionar", async () => {
    vi.stubGlobal("navigator", { ...navigator, clipboard: undefined });
    const { container } = summary();
    fireEvent.click(screen.getByRole("button", { name: "Copiar citação" }));
    await waitFor(() => expect(container.querySelector(".copy-citation-text")?.textContent).toContain("tabela SIDRA 9606"));
  });
});

describe("selo de proveniência", () => {
  it("fonte, licença e versão dos dados rotuladas, com Copiar citação", () => {
    const { container } = wrap(<KpiInfo kpi={kpi} releaseId={RELEASE} />);
    const labels = [...container.querySelectorAll(".seal-label")].map((e) => e.textContent);
    expect(labels).toEqual(["Fonte", "Licença", "Versão dos dados (release)"]);
    expect(container.querySelector(".seal-source")?.textContent).toContain("IBGE · Tabela SIDRA 9606, variável 93");
    expect(screen.getByRole("link", { name: /Reuso livre/ })).toBeTruthy();
    expect(container.querySelector(".meta-seal code")?.textContent).toBe("f1b77232");
    expect(screen.getByRole("button", { name: "Copiar citação do indicador" })).toBeTruthy();
  });
});
