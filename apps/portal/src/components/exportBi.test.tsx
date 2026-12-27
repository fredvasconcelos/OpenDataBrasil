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

// Pacote BI (ADR-0065): o formato aparece na janela, explica o ZIP e vai no pedido.
describe("exportação em formato BI", () => {
  it("envia format=bi e salva o ZIP com o nome da API", async () => {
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
        return new Response(new Blob(["zip"]), { headers: { "content-disposition": `attachment; filename="${kpi.kpi_id}_${level}_bi.zip"` } });
      }
      return Response.json([]);
    }) as typeof fetch;
    render(
      <NextIntlClientProvider locale="pt-BR" messages={messages}>
        <DataExport kpi={kpi} level={level} dimensions={[]} />
      </NextIntlClientProvider>,
    );
    fireEvent.click(screen.getByRole("button", { name: messages.export.openDialog }));
    const radio = screen.getByRole("radio", { name: messages.export.formatBi });
    expect(screen.queryByText(messages.export.biNote)).toBeNull();
    fireEvent.click(radio);
    expect(screen.getByText(messages.export.biNote)).toBeTruthy();
    const download = screen.getByRole("button", { name: messages.export.download });
    await waitFor(() => expect((download as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(download);
    await waitFor(() => expect(saved.names).toEqual([`${kpi.kpi_id}_${level}_bi.zip`]));
    expect(bodies[0]).toMatchObject({ kpi_id: kpi.kpi_id, format: "bi" });
  });
});
