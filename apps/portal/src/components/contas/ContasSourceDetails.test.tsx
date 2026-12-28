import { render, screen } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { describe, expect, it } from "vitest";
import messages from "../../../messages/pt-BR.json";
import type { ContasTable } from "@/lib/contas/types";
import { ContasSourceDetails } from "./ContasSourceDetails";

const table: ContasTable = {
  lens: "A", geography_key: "municipio:2506301", group_by: "value_source", filters: ["function:10"],
  sort: "value", page: 1, page_size: 10, pages: 1, rows_total: 1, value_total: 100, page_value: 100, rows: [], notes: [],
  provenance: { release_id: "teste", tables: [], periods: ["2025M01"], partial: false, source_components: [
    { source_id: "cgu", label: "CGU", value: 100, value_exact: "100.000000", periods: ["2025M01"], instructions: "Conferir o recorte.", reference_url: "https://portaldatransparencia.gov.br/transferencias/consulta" },
  ] },
};

describe("composição por fonte", () => {
  it("mostra os valores da API e preserva todos os filtros no link de conferência", () => {
    render(<NextIntlClientProvider locale="pt-BR" messages={messages}><ContasSourceDetails table={table} territory="Guarabira" area="Saúde" /></NextIntlClientProvider>);
    expect(screen.getByText("Guarabira · jan/2025 · Saúde")).toBeDefined();
    const link = screen.getByRole("link", { name: /Consultar composição/ });
    const url = new URL(link.getAttribute("href")!, "http://portal");
    expect(url.searchParams.getAll("periods")).toEqual(["2025M01"]);
    expect(url.searchParams.getAll("filter")).toEqual(["function:10"]);
    expect(url.searchParams.get("geography_key")).toBe("municipio:2506301");
    expect(screen.getByText(/não aplicam esses filtros automaticamente/)).toBeDefined();
  });
});
