import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { afterEach, describe, expect, it, vi } from "vitest";

import messages from "../../messages/pt-BR.json";
import { navFixture } from "../lib/fixtures";
import { allKpis } from "../lib/state";
import { DataExport } from "./ExportMenu";

const saved = vi.hoisted(() => ({ names: [] as string[] }));
vi.mock("../lib/download", async (original) => ({
  ...(await original<typeof import("../lib/download")>()),
  saveBlob: (_blob: Blob, name: string) => saved.names.push(name),
}));

const realFetch = globalThis.fetch;
afterEach(() => {
  cleanup();
  globalThis.fetch = realFetch;
  saved.names.length = 0;
});

// Modelo para BI (ADR-0065): a caixa aparece na janela, explica o ZIP e vai no pedido.
function abrir() {
  const kpi = allKpis(navFixture)[0]!;
  const level = kpi.levels[0]!;
  const bodies: Record<string, unknown>[] = [];
  globalThis.fetch = vi.fn(async (url: string | URL, init?: RequestInit) => {
    const path = String(url);
    if (path.includes("/export-options")) {
      return Response.json({ release_id: "r", within: null, territory_counts: { [level]: 27 }, max_rows: 10_000 });
    }
    if (path.includes("/exports")) {
      bodies.push(JSON.parse(String(init?.body)));
      return new Response(new Blob(["zip"]), { headers: { "content-disposition": 'attachment; filename="arquivo.zip"' } });
    }
    return Response.json([]);
  }) as typeof fetch;
  render(
    <NextIntlClientProvider locale="pt-BR" messages={messages}>
      <DataExport kpi={kpi} level={level} dimensions={[]} />
    </NextIntlClientProvider>,
  );
  fireEvent.click(screen.getByRole("button", { name: messages.export.openDialog }));
  return { kpi, bodies };
}

const caixa = () => screen.getByRole<HTMLInputElement>("checkbox", { name: messages.export.starModel });
const descricao = () => caixa().getAttribute("aria-describedby")!.split(" ").map((id) => document.getElementById(id)?.textContent);
const formato = (name: string) => fireEvent.click(screen.getByRole("radio", { name }));
async function baixar() {
  const botao = screen.getByRole<HTMLButtonElement>("button", { name: messages.export.download });
  await waitFor(() => expect(botao.disabled).toBe(false));
  fireEvent.click(botao);
  await waitFor(() => expect(saved.names).toEqual(["arquivo.zip"]));
}

describe("modelo para BI na exportação", () => {
  it("não oferece BI como formato", () => {
    abrir();
    expect(screen.getAllByRole("radio").map((r) => r.closest("label")!.textContent)).toEqual(["CSV", "XLSX", "Parquet", "JSON", messages.export.formatPowerBi]);
    expect(caixa().checked).toBe(false);
    expect(descricao()).toEqual([messages.export.starModelNote]);
  });

  it.each(["CSV", "XLSX", "Parquet"])("%s marcado envia modelo estrela no formato escolhido", async (nome) => {
    const { bodies } = abrir();
    formato(nome);
    fireEvent.click(caixa());
    await baixar();
    expect(bodies[0]).toMatchObject({ format: nome.toLowerCase(), modelo: "estrela" });
  });

  it("desmarcado não envia modelo", async () => {
    const { bodies } = abrir();
    await baixar();
    expect(bodies[0]).toMatchObject({ format: "csv" });
    expect(bodies[0]).not.toHaveProperty("modelo");
  });

  it.each([
    ["JSON", messages.export.starModelJson],
    [messages.export.formatPowerBi, messages.export.starModelPowerBi],
  ])("%s desativa a caixa e mostra a razão", (nome, razao) => {
    abrir();
    fireEvent.click(caixa());
    formato(nome);
    expect(caixa().disabled).toBe(true);
    expect(caixa().checked).toBe(false);
    expect(descricao()).toEqual([messages.export.starModelNote, razao]);
    expect(screen.getByText(razao)).toBeTruthy();
  });

  it("JSON depois de marcar não leva modelo no pedido", async () => {
    const { bodies } = abrir();
    fireEvent.click(caixa());
    formato("JSON");
    await baixar();
    expect(bodies[0]).toMatchObject({ format: "json" });
    expect(bodies[0]).not.toHaveProperty("modelo");
  });
});
