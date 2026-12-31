import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { afterEach, describe, expect, it, vi } from "vitest";

import { api } from "@/lib/api";
import { saveBlob } from "@/lib/download";
import { navFixture } from "@/lib/fixtures";
import { allKpis } from "@/lib/state";
import type { ExportOptions, Kpi } from "@/lib/types";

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

type PowerBi = ExportOptions["powerbi"];

async function abrir(indicador: Kpi, periodos: string[] = [], powerbi?: PowerBi) {
  vi.spyOn(api, "geographies").mockResolvedValue([{
    geography_key: "uf:29", name: "Bahia", level_id: "uf", level_name: null,
    territory_code: "29", uf_abbreviation: "BA", parent_key: null,
  }]);
  vi.spyOn(api, "exportOptions").mockResolvedValue({
    release_id: "r", within: null, territory_counts: { brasil: 1, uf: 27 }, max_rows: 10, powerbi,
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
  it("explica o conteúdo do ZIP na escolha do formato", async () => {
    await abrir(kpi);
    const formato = screen.getByRole("group", { name: t.format });
    expect(document.getElementById(formato.getAttribute("aria-describedby")!)?.textContent).toBe(t.zipNote);
  });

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

describe("modelo do Power BI na janela de exportação", () => {
  const municipal: Kpi = { ...kpi, levels: ["brasil", "uf", "municipio"] };
  const confere: PowerBi = { classe: "soma_confere", niveis_sugeridos: ["municipio"], modelo_disponivel: true };
  const diverge: PowerBi = { classe: "soma_diverge", niveis_sugeridos: ["municipio", "uf", "brasil"], modelo_disponivel: true };
  const links = () => screen.queryAllByRole<HTMLAnchorElement>("link", { name: /modelo do Power BI \(ZIP\)/ });
  const marcarBrasil = () => fireEvent.click(screen.getByRole("checkbox", { name: messages.levels.brasil }));

  it.each([
    ["confere", confere, t.powerBiConfirmed],
    ["diverge", diverge, t.powerBiDivergent],
  ])("%s: um link municipal, explicação da classe e consulta M como alternativa", async (_, bloco, nota) => {
    const mostrar = await abrir(municipal, [], bloco);
    marcarBrasil();
    expect(links()).toHaveLength(1);
    expect(links()[0]!.textContent).toBe(t.powerBiDownload);
    const url = new URL(links()[0]!.href);
    expect(url.pathname.endsWith("/modelo.zip")).toBe(true);
    expect(url.searchParams.get("level")).toBe("municipio");
    expect(url.search).not.toMatch(/chave|key|token/i);
    expect(screen.getByText(nota)).toBeTruthy();
    expect(mostrar.classList.contains("primary")).toBe(false);
    fireEvent.click(mostrar);
    expect(screen.getAllByRole("group", { name: "Código em Power Query M" })).toHaveLength(2);
  });

  it.each(["nao_somavel", "sem_municipio", null] as const)("classe %s: um modelo por nível, sem nota", async (classe) => {
    await abrir(municipal, [], { classe, niveis_sugeridos: [], modelo_disponivel: true });
    marcarBrasil();
    expect(links().map((a) => new URL(a.href).searchParams.get("level"))).toEqual(["brasil", "uf"]);
    expect(links()[0]!.textContent).toContain(messages.levels.brasil);
    for (const nota of [t.powerBiConfirmed, t.powerBiDivergent]) expect(screen.queryByText(nota)).toBeNull();
  });

  it.each([
    ["ausente", undefined],
    ["nulo", null],
    ["indisponível", { classe: null, niveis_sugeridos: [], modelo_disponivel: false }],
  ])("bloco %s: a consulta M é a ação principal", async (_, bloco) => {
    const mostrar = await abrir(municipal, [], bloco);
    await waitFor(() => expect(mostrar.disabled).toBe(false));
    expect(links()).toHaveLength(0);
    expect(mostrar.classList.contains("primary")).toBe(true);
    expect(screen.getByText(t.powerBiUnavailable)).toBeTruthy();
  });

  it("um modelo por grão, com os mesmos parâmetros da consulta M", async () => {
    const meses = ["2025M01", "2025M02"];
    const mostrar = await abrir({
      ...municipal, periods: meses, time_grains: [
        { grain: "mes", label: "Mês", periods: meses, complete_periods: meses },
        { grain: "ano", label: "Ano", periods: ["2025"], complete_periods: [] },
      ],
    }, [], confere);
    fireEvent.click(screen.getByRole("checkbox", { name: /Ano derivado/ }));
    expect(links().map((a) => a.textContent)).toEqual([`${t.powerBiDownload}: Mês`, `${t.powerBiDownload}: Ano`]);
    const anual = new URL(links()[1]!.href).searchParams;
    fireEvent.click(mostrar);
    const codigo = screen.getByRole("region", { name: `${kpi.kpi_id}_uf_ano` }).textContent!;
    for (const [nome, valor] of anual) {
      if (nome !== "level") expect(codigo).toContain(`${nome} = "${valor}"`);
    }
  });

  it("com recorte de estado, não promete a comparação e usa o nível escolhido", async () => {
    await abrir(municipal, [], diverge);
    fireEvent.change(screen.getByRole("combobox", { name: t.state }), { target: { value: "uf:29" } });
    await screen.findByText(t.powerBiDivergentOtherLevel);
    expect(new URL(links()[0]!.href).searchParams.get("level")).toBe("uf");
    expect(screen.queryByText(t.powerBiDivergent)).toBeNull();
  });

  it("recorte bloqueado vira botão desabilitado e o Tab fica na janela", async () => {
    await abrir({ ...municipal, exclusive_dimensions: true }, [], confere);
    fireEvent.click(screen.getByRole("radio", { name: "CSV" }));
    fireEvent.click(screen.getByRole("checkbox", { name: "Cor ou raça" }));
    fireEvent.click(screen.getByRole("radio", { name: t.formatPowerBi }));
    expect(links()).toHaveLength(0);
    expect(screen.getByRole<HTMLButtonElement>("button", { name: t.powerBiDownload }).disabled).toBe(true);
    const primeiro = screen.getByRole("button", { name: t.selectAll });
    // Com o recorte bloqueado, o último controle habilitado é "Cancelar".
    const ultimo = within(screen.getByRole("dialog")).getByRole("button", { name: t.cancel });
    ultimo.focus();
    fireEvent.keyDown(document, { key: "Tab" });
    expect(document.activeElement).toBe(primeiro);
    fireEvent.keyDown(document, { key: "Tab", shiftKey: true });
    expect(document.activeElement).toBe(ultimo);
  });
});
