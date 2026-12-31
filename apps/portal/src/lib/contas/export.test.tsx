import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ContasExport } from "@/components/contas/ContasExport";

import messages from "../../../messages/pt-BR.json";
import { contasBiPath, type ContasBiFilters } from "./export";

const download = vi.hoisted(() => vi.fn());
vi.mock("@/lib/download", () => ({ saveBlob: download }));

const FILTERS: ContasBiFilters = { lens: "A", geography_key: "uf:25", periods: ["2025"], group_by: "recipient", filter: ["function:10"], sort: "name" };

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  download.mockClear();
});

const button = () => {
  render(
    <NextIntlClientProvider locale="pt-BR" messages={messages}>
      <ContasExport filters={FILTERS} />
    </NextIntlClientProvider>,
  );
  return screen.getByRole("button", { name: messages.export.toBi });
};

describe("exportar as contas para BI", () => {
  it("usa a rota das contas com formato csv por padrão e os filtros da tabela", () => {
    const url = new URL(contasBiPath(FILTERS), "http://portal.invalid");
    expect(url.pathname).toBe("/odb-api/contas/export");
    expect([...url.searchParams]).toEqual([
      ["format", "csv"],
      ["lens", "A"],
      ["geography_key", "uf:25"],
      ["periods", "2025"],
      ["group_by", "recipient"],
      ["filter", "function:10"],
      ["sort", "name"],
    ]);
  });

  it("oferece CSV, XLSX e Parquet, com CSV marcado, num grupo rotulado", () => {
    button();
    const grupo = screen.getByRole("group", { name: messages.export.contasFormat });
    const opcoes = within(grupo).getAllByRole<HTMLInputElement>("radio");
    expect(opcoes.map((o) => o.closest("label")!.textContent)).toEqual(["CSV", "XLSX", "Parquet"]);
    expect(opcoes.map((o) => o.checked)).toEqual([true, false, false]);
  });

  it.each(["CSV", "XLSX", "Parquet"])("pede o ZIP em %s", async (nome) => {
    const fetch = vi.fn().mockResolvedValue(new Response("zip"));
    vi.stubGlobal("fetch", fetch);
    const botao = button();
    fireEvent.click(screen.getByRole("radio", { name: nome }));
    fireEvent.click(botao);
    await vi.waitFor(() => expect(download).toHaveBeenCalledWith(expect.anything(), `contas_A_${nome.toLowerCase()}.zip`));
    expect(new URL(String(fetch.mock.calls[0]![0]), "http://portal.invalid").searchParams.get("format")).toBe(nome.toLowerCase());
  });

  it("avisa o que vem no ZIP, ligado ao botão", () => {
    const nota = button().getAttribute("aria-describedby")!;
    expect(document.getElementById(nota)?.textContent).toBe(messages.export.toBiNote);
  });

  it("baixa o arquivo com o nome da resposta", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("zip", { headers: { "content-disposition": 'attachment; filename="contas.zip"' } })));
    fireEvent.click(button());
    await vi.waitFor(() => expect(download).toHaveBeenCalledWith(expect.anything(), "contas.zip"));
  });

  it("mostra a falha da API", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({ error: { code: "x", message: "recorte grande demais" } }, { status: 422 })));
    fireEvent.click(button());
    expect((await screen.findByRole("alert")).textContent).toContain("recorte grande demais");
  });
});
