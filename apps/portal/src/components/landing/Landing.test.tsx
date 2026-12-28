import { cleanup, render, screen, within } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import messages from "../../../messages/pt-BR.json";
import { Landing, type LandingProps } from "./Landing";

// Sem animação (prefers-reduced-motion): os números aparecem já no valor final.
beforeEach(() => {
  vi.stubGlobal("matchMedia", (query: string) => ({
    matches: query.includes("reduce"),
    media: query,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  }));
  vi.stubGlobal(
    "IntersectionObserver",
    class {
      observe() {}
      disconnect() {}
    },
  );
  HTMLCanvasElement.prototype.getContext = (() => null) as unknown as HTMLCanvasElement["getContext"];
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const base: LandingProps = {
  counts: { tables: 5147, kpis: 12107, themes: 210, subthemes: 5147, planned: 0 },
  mainThemes: 20,
  contador: { linhas_processadas: 7_180_000_000, texto: "mais de 7,1 bilhões", atualizado_em: "2026-12-05T12:00:00Z" } as LandingProps["contador"],
  releaseId: "062868ba-5742-4dc9-b21f-0450489de24e",
  metrics: null,
  institutions: [
    { key: "ibge", mark: "IBGE", name: "Instituto Brasileiro de Geografia e Estatística" },
    { key: "ms", mark: "MS", name: "Ministério da Saúde" },
  ],
};

function renderLanding(props: Partial<LandingProps> = {}) {
  return render(
    <NextIntlClientProvider locale="pt-BR" messages={messages}>
      <Landing {...base} {...props} />
    </NextIntlClientProvider>,
  );
}

describe("Landing (ADR-0049)", () => {
  it("o topo traz a mensagem e as ações primeiro e, abaixo, as visualizações e as UFs de onde vêm (versão D)", () => {
    renderLanding({
      metrics: {
        views: 12345,
        countries: 3,
        since: "2026-11-15T00:00:00Z",
        origins: [
          { name: "São Paulo", share: 31.2 },
          { name: "Minas Gerais", share: 12 },
        ],
      },
    });
    const title = screen.getByRole("heading", { level: 1, name: /Os dados oficiais do Brasil/ });
    const explore = screen.getByRole("link", { name: "Explorar os dados" });
    const views = screen.getByRole("region", { name: "Visualizações do portal" });
    // A mensagem e a ação vêm antes das visualizações no documento.
    expect(title.compareDocumentPosition(views) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(explore.compareDocumentPosition(views) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(within(views).getAllByText("12.345").length).toBeGreaterThan(0);
    expect(within(views).getByText(/mais acessos de São Paulo e Minas Gerais/)).toBeTruthy();
    expect(within(views).getByRole("link", { name: "Ver métricas" }).getAttribute("href")).toBe("/metricas");
    expect(within(views).queryByText(/linhas/)).toBeNull();
    expect(screen.queryByText(/Preparando os dados oficiais/)).toBeNull();
  });

  it("sem coleta de acessos, o topo diz que a contagem ainda não começou", () => {
    renderLanding();
    const hero = screen.getByRole("region", { name: "Visualizações do portal" });
    expect(within(hero).getByText(/quando a coleta de acessos começar/)).toBeTruthy();
    expect(within(hero).queryByText(/bi\b/)).toBeNull();
  });

  it("o fluxo de dados termina nos temas principais e não mostra seções", () => {
    renderLanding();
    const flow = screen.getByRole("heading", { name: "Do maior volume ao que você consulta" }).parentElement as HTMLElement;
    expect(within(flow).getByText("mais de")).toBeTruthy();
    expect(within(flow).getAllByText("7,1 bi").length).toBeGreaterThan(0);
    expect(within(flow).getAllByText("20").length).toBeGreaterThan(0);
    expect(within(flow).getByText("temas principais")).toBeTruthy();
    expect(within(flow).queryByText("seções")).toBeNull();
  });

  it("cada etapa do caminho traz o texto, e 'Em todas as etapas' fica na caixa da Coleta", () => {
    renderLanding();
    const steps = screen.getByRole("list", { name: "Etapas do caminho dos dados" });
    expect(within(steps).getByRole("heading", { name: "Processamento" })).toBeTruthy();
    expect(within(steps).getByText(/cada total é conferido com o valor oficial/)).toBeTruthy();
    const collect = within(steps).getByRole("heading", { name: "Arquivo original" }).closest("li") as HTMLElement;
    expect(within(collect).getByText("Em todas as etapas")).toBeTruthy();
    expect(document.querySelectorAll(".landing-always")).toHaveLength(1);
  });

  it("sem setas de carrossel, nota das ilustrações nem aviso das marcas", () => {
    renderLanding();
    expect(screen.queryByRole("button", { name: /Passo anterior|Próximo passo/ })).toBeNull();
    expect(screen.queryByText(/Ilustrações com dados reais/)).toBeNull();
    expect(screen.queryByText(/As marcas pertencem/)).toBeNull();
  });
});
