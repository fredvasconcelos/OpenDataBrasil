import { existsSync } from "node:fs";
import { join } from "node:path";

import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { createTranslator, NextIntlClientProvider } from "next-intl";
import { afterEach, describe, expect, it, vi } from "vitest";

import { Footer } from "@/components/Footer";

import messages from "../../../../messages/pt-BR.json";
import ApiDocsPage, { generateMetadata } from "./page";

vi.mock("next/navigation", () => ({ usePathname: () => "/api/documentacao" }));
vi.mock("next-intl/server", () => ({
  getTranslations: async (namespace: "apiDocs") => createTranslator({ locale: "pt-BR", messages, namespace }),
}));

const IDS = [
  "inicio-rapido",
  "autenticacao-e-quotas",
  "release",
  "paginacao-e-erros",
  "rotas",
  "o-que-vem-no-pacote",
  "power-bi",
  "excel-python-r",
  "termos-e-licencas",
];
const wrap = (ui: React.ReactNode) =>
  render(
    <NextIntlClientProvider locale="pt-BR" messages={messages} timeZone="America/Sao_Paulo">
      {ui}
    </NextIntlClientProvider>,
  );
const page = async () => wrap(await ApiDocsPage());

afterEach(() => {
  cleanup();
  window.sessionStorage.clear();
});

describe("página da documentação da API", () => {
  it("tem título e descrição", async () => {
    expect(await generateMetadata()).toEqual({ title: messages.apiDocs.metaTitle, description: messages.apiDocs.description });
  });

  it("tem as seções na ordem, com ids estáveis e título, e o índice aponta para todas", async () => {
    const { container } = await page();
    const sections = Array.from(container.querySelectorAll("section.docs-section"));
    expect(sections.map((s) => s.id)).toEqual(IDS);
    expect(sections.every((s) => s.querySelector("h2")?.textContent)).toBe(true);
    const toc = Array.from(container.querySelectorAll(".docs-toc a"));
    expect(toc.map((a) => a.getAttribute("href"))).toEqual(IDS.map((id) => `#${id}`));
    expect(toc.map((a) => a.textContent)).toEqual(sections.map((s) => s.querySelector("h2")!.textContent));
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    const ids = Array.from(container.querySelectorAll("[id]"), (n) => n.id);
    expect(new Set(ids).size).toBe(ids.length);
  });

  it("leva à conta, aos termos e à documentação interativa", async () => {
    const { container } = await page();
    const hrefs = new Set(Array.from(container.querySelectorAll("a"), (a) => a.getAttribute("href")));
    for (const href of ["/conta/entrar", "/conta", "/termos", "/sobre#fontes", "https://api.opendatabrasil.org/docs"]) {
      expect(hrefs).toContain(href);
    }
    // /conta/chaves só aceita POST: não serve de link.
    expect(hrefs).not.toContain("/conta/chaves");
  });

  it("mostra a primeira chamada com a chave na variável de ambiente, nunca na URL", async () => {
    const { container } = await page();
    const code = Array.from(container.querySelectorAll("pre"), (p) => p.textContent ?? "");
    expect(code).toContain('curl -H "Authorization: Bearer $ODB_CHAVE" https://api.opendatabrasil.org/api/v1/release');
    expect(code.join("\n")).not.toMatch(/\?[^\s"]*(key|chave|token)=/i);
  });

  it("lista as operações do contrato com método, resumo e link direto, omitindo /health", async () => {
    await page();
    const routes = within(screen.getByRole("region", { name: messages.apiDocs.routes.title }));
    const catalog = within(routes.getByRole("region", { name: "catálogo" }));
    const release = catalog.getByRole("link", { name: "/api/v1/release" });
    const releaseItem = within(release.closest("li")!);
    expect(releaseItem.getByText("GET")).toBeTruthy();
    expect(releaseItem.getByText("Release ativo")).toBeTruthy();
    expect(release.getAttribute("href")).toBe(
      "https://api.opendatabrasil.org/docs#/cat%C3%A1logo/release_api_v1_release_get",
    );
    const accounts = within(routes.getByRole("region", { name: "Minhas chaves" }));
    expect(accounts.getByRole("link", { name: "/api/v1/conta/chaves" }).getAttribute("href")).toBe(
      "https://api.opendatabrasil.org/docs#/Minhas%20chaves/issue_key_api_v1_conta_chaves_post",
    );
    expect(routes.queryByRole("link", { name: "/health" })).toBeNull();
  });

  it("mantém o modelo para BI e ensina a conexão direta pela consulta nula com o arquivo em memória", async () => {
    await page();
    const powerBi = within(screen.getByRole("region", { name: messages.apiDocs.powerBi.title }));
    expect(powerBi.getAllByRole("heading", { level: 3 }).map((node) => node.textContent)).toEqual([
      messages.apiDocs.powerBi.model.title,
      messages.apiDocs.powerBi.direct.title,
      messages.apiDocs.powerBi.package.title,
    ]);
    const passos = powerBi.getAllByRole("list")[0]!.textContent!;
    expect(passos).toMatch(/Baixe.*confirme o Servidor.*Básica.*Atualize/);
    for (const estado of ["derived_sum", "partial_sum"]) {
      expect(powerBi.getByText(estado, { selector: "code" })).toBeTruthy();
    }
    const code = powerBi.getByRole("group", { name: "Código em Power Query M" }).textContent;
    expect(code).toMatch(/Parquet\.Document\(\s*Binary\.Buffer\(\s*Web\.Contents\(/);
    expect(code).toContain('RelativePath = "api/v1/kpis/sinesp_homicidio_doloso/dados.parquet"');
    expect(code).toContain('Query = [level = "municipio", dimensions = "sexosinesp"]');
    expect(code).not.toMatch(/Authorization|Bearer|chave|token/i);
    expect(powerBi.queryByRole("link", { name: /\.pq/ })).toBeNull();
    expect(powerBi.getByText(messages.export.showQueries).closest("p")?.textContent).toContain(messages.export.openDialog);
    expect(powerBi.getByText("Obter dados → Consulta nula")).toBeTruthy();
    expect(powerBi.getByText("Página Inicial → Editor Avançado")).toBeTruthy();
    expect(screen.queryByText(/Obter dados → (Parquet|Web)/i)).toBeNull();
    expect(powerBi.getAllByText("Básica", { selector: "strong" }).length).toBeGreaterThan(0);
    expect(powerBi.getAllByRole("note")).toHaveLength(6);
    expect(powerBi.getByText(messages.apiDocs.powerBi.validationWarning).closest(".callout")?.classList.contains("is-warning")).toBe(true);
  });

  it("lista o que vem no ZIP e separa os arquivos puros da API", async () => {
    await page();
    const pacote = within(screen.getByRole("region", { name: messages.apiDocs.package.title }));
    const itens = pacote.getAllByRole("listitem").map((item) => item.textContent);
    expect(itens).toHaveLength(5);
    for (const [i, nome] of ["LEIA-ME.pdf", "dados.csv", "metadados.xlsx", "metadados.json", "SHA256SUMS.txt"].entries()) {
      expect(itens[i]).toContain(nome);
    }
    for (const nome of ["dados.parquet", "modelo.pbit", "modelo.zip"]) {
      expect(pacote.getAllByText(nome, { selector: "code" }).length).toBeGreaterThan(0);
    }
  });

  it("documenta o modelo estrela, o apelido bi e o formato das contas", async () => {
    await page();
    const pacote = screen.getByRole("region", { name: messages.apiDocs.package.title }).textContent!;
    expect(pacote).toMatch(/modelo aceita plano \(padrão.*ou estrela/);
    expect(pacote).toContain("format=bi é um apelido obsoleto");
    expect(pacote).toMatch(/contas\/export.*csv \(padrão\), xlsx ou parquet/);
    const tools = screen.getByRole("region", { name: messages.apiDocs.tools.title });
    expect(tools.textContent).toContain('"modelo": modelo');
  });

  it("não publica mais o kit do Power Query", () => {
    expect(existsSync(join(process.cwd(), "public", "downloads", "opendatabrasil-power-query.pq"))).toBe(false);
  });

  it("oferece o cliente Python e alterna os exemplos de paginação e exportação entre Python e R", async () => {
    await page();
    const tools = within(screen.getByRole("region", { name: messages.apiDocs.tools.title }));
    expect(tools.getByRole("link", { name: messages.apiDocs.tools.scripts.download }).getAttribute("href")).toBe(
      "/downloads/opendatabrasil_api.py",
    );
    const tableTabs = within(tools.getByRole("tablist", { name: messages.apiDocs.tools.scripts.tableTitle }));
    expect(tools.getAllByRole("tabpanel", { name: "Python" }).map((node) => node.textContent)).toEqual([
      expect.stringContaining('~pl.col("sexosinesp_e_total")'),
      expect.stringContaining('pagina["total_rows"]'),
      expect.stringContaining('f"{base}/exports"'),
    ]);
    fireEvent.click(tableTabs.getByRole("tab", { name: "R" }));
    expect(tools.getAllByRole("tabpanel", { name: "R" }).map((node) => node.textContent)).toEqual([
      expect.stringContaining("!dados$sexosinesp_e_total"),
      expect.stringContaining("pagina$total_rows"),
      expect.stringContaining('req_url_path_append("exports")'),
    ]);
  });

  it("o rodapé leva à documentação", () => {
    wrap(<Footer />);
    expect(screen.getByRole("link", { name: messages.apiDocs.navLink }).getAttribute("href")).toBe("/api/documentacao");
  });
});
