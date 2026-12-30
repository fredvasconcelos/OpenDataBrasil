import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { afterEach, describe, expect, it, vi } from "vitest";

import { api } from "@/lib/api";
import { saveBlob } from "@/lib/download";
import { navFixture } from "@/lib/fixtures";
import { allKpis } from "@/lib/state";
import type { Kpi } from "@/lib/types";

import messages from "../../messages/pt-BR.json";
import { DataExport } from "./ExportMenu";

vi.mock("@/lib/download", () => ({ saveBlob: vi.fn() }));
const t = messages.export;
const kpi = allKpis(navFixture)[1]!;

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

async function abrir(indicador: Kpi, periodos: string[] = []) {
  vi.spyOn(api, "geographies").mockResolvedValue([{
    geography_key: "uf:29", name: "Bahia", level_id: "uf", level_name: null,
    territory_code: "29", uf_abbreviation: "BA", parent_key: null,
  }]);
  vi.spyOn(api, "exportOptions").mockResolvedValue({
    release_id: "r", within: null, territory_counts: { brasil: 1, uf: 27 }, max_rows: 10,
  });
  vi.spyOn(api, "exportFile").mockRejectedValue(new Error("O Power BI não deve baixar um arquivo."));
  render(
    <NextIntlClientProvider locale="pt-BR" messages={messages} timeZone="America/Sao_Paulo">
      <DataExport kpi={indicador} level="uf" dimensions={["c2"]} categories={["c2:1", "c86:2"]}
        periods={periodos} correction="ipca" />
    </NextIntlClientProvider>,
  );
  fireEvent.click(screen.getByRole("button", { name: t.openDialog }));
  fireEvent.click(screen.getByRole("radio", { name: t.formatPowerBi }));
  await screen.findByRole("option", { name: "Bahia" });
  return screen.getByRole<HTMLButtonElement>("button", { name: t.showQueries });
}

describe("Power BI na janela de exportação", () => {
  it("avisa sobre o teto, gera uma consulta por nível e permite copiar sem baixar", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal("navigator", { clipboard: { writeText } });
    const mostrar = await abrir(kpi);
    fireEvent.click(screen.getByRole("checkbox", { name: messages.levels.brasil }));
    fireEvent.change(screen.getByRole("combobox", { name: t.state }), { target: { value: "uf:29" } });
    await waitFor(() => expect(mostrar.disabled).toBe(false));
    expect(screen.getByRole("status").textContent).toContain("supera o limite do portal");
    fireEvent.click(mostrar);
    expect(screen.getAllByRole("button", { name: /Copiar código em Power Query M/ })).toHaveLength(2);
    for (const nivel of ["brasil", "uf"]) {
      const nome = `${kpi.kpi_id}_${nivel}`;
      const consulta = within(screen.getByRole("region", { name: nome }));
      expect(consulta.getByRole("heading", { name: nome })).toBeTruthy();
      const codigo = consulta.getByRole("group").textContent;
      expect(codigo).toContain(`Query = [level = "${nivel}", dimensions = "c2", categories = "c2:1", within = "uf:29", correction = "ipca"]`);
      fireEvent.click(consulta.getByRole("button", { name: /Copiar/ }));
      expect(writeText).toHaveBeenLastCalledWith(codigo);
      expect((await consulta.findByText(messages.apiDocs.copied)).getAttribute("aria-live")).toBe("polite");
    }
    expect(screen.getAllByRole("listitem")).toHaveLength(4);
    expect(screen.getByText("Obter dados → Consulta nula")).toBeTruthy();
    expect(screen.getByText("Dados → Obter Dados → De Outras Fontes → Consulta Nula")).toBeTruthy();
    expect(screen.getByText("Básica")).toBeTruthy();
    expect(api.exportFile).not.toHaveBeenCalled();
    expect(saveBlob).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: t.editQuery }));
    expect(screen.getByRole<HTMLSelectElement>("combobox").value).toBe("uf:29");
    expect(screen.queryByText(/Binary.Buffer/)).toBeNull();
  });

  it("separa os grãos e preserva os períodos escolhidos apenas no grão correspondente", async () => {
    const meses = ["2025M01", "2025M02"];
    const mostrar = await abrir({
      ...kpi, periods: meses, time_grains: [
        { grain: "mes", label: "Mês", periods: meses, complete_periods: meses },
        { grain: "ano", label: "Ano", periods: ["2025"], complete_periods: [] },
      ],
    }, ["2025M01"]);
    fireEvent.click(screen.getByRole("checkbox", { name: /Ano derivado/ }));
    fireEvent.click(screen.getByRole("checkbox", { name: messages.levels.brasil }));
    fireEvent.click(mostrar);
    const consultas = screen.getAllByRole("group", { name: "Código em Power Query M" });
    expect(consultas).toHaveLength(4);
    for (const nivel of ["brasil", "uf"]) {
      const nome = `${kpi.kpi_id}_${nivel}`;
      const mensal = screen.getByRole("region", { name: nome }).textContent;
      const anual = screen.getByRole("region", { name: `${nome}_ano` }).textContent;
      expect(mensal).toContain('periods = "2025M01"');
      expect(mensal).not.toContain("grain =");
      expect(anual).toContain('grain = "ano"');
      expect(anual).not.toContain("periods =");
    }
  });

  it("consulta a cobertura de cada nível quando não há períodos em comum", async () => {
    const mostrar = await abrir({ ...kpi, periods_by_level: { brasil: ["2022"], uf: ["2023"] } });
    fireEvent.click(screen.getByRole("checkbox", { name: messages.levels.brasil }));
    fireEvent.click(mostrar);
    const consultas = screen.getAllByRole("group", { name: "Código em Power Query M" });
    expect(consultas).toHaveLength(2);
    for (const consulta of consultas) expect(consulta.textContent).not.toContain("periods =");
    fireEvent.keyDown(document, { key: "Escape" });
    expect(document.activeElement).toBe(screen.getByRole("button", { name: t.openDialog }));
  });

  it("impede detalhamentos exclusivos sem restringir os formatos de arquivo", async () => {
    const mostrar = await abrir({ ...kpi, exclusive_dimensions: true });
    const detalhe = screen.getByRole<HTMLInputElement>("checkbox", { name: "Cor ou raça" });
    expect(detalhe.disabled).toBe(true);
    expect(screen.getByText(t.powerBiDetails)).toBeTruthy();
    fireEvent.click(screen.getByRole("radio", { name: "CSV" }));
    expect(detalhe.disabled).toBe(false);
    fireEvent.click(detalhe);
    fireEvent.click(screen.getByRole("radio", { name: t.formatPowerBi }));
    expect(mostrar.disabled).toBe(true);
    fireEvent.click(detalhe);
    expect(mostrar.disabled).toBe(false);
  });
});
