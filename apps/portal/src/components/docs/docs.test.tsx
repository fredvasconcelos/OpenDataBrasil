import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { renderToString } from "react-dom/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import messages from "../../../messages/pt-BR.json";
import { Callout } from "./Callout";
import { CodeBlock } from "./CodeBlock";
import { CodeTabs, LANGUAGE_STORAGE_KEY, type CodeSample } from "./CodeTabs";
import { DocsLayout } from "./DocsLayout";
import { EndpointList } from "./EndpointList";

const texts = messages.apiDocs;
const provide = (ui: React.ReactNode) => (
  <NextIntlClientProvider locale="pt-BR" messages={messages} timeZone="America/Sao_Paulo">
    {ui}
  </NextIntlClientProvider>
);
const wrap = (ui: React.ReactNode) => render(provide(ui));
const clipboard = (writeText: unknown) => Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
const KEY = "teste-".repeat(6);

beforeEach(() => window.sessionStorage.clear());
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("CodeBlock", () => {
  it("copia o código exato e anuncia em aria-live, que se limpa depois", async () => {
    vi.useFakeTimers();
    const writeText = vi.fn().mockResolvedValue(undefined);
    clipboard(writeText);
    const code = `export ODB_CHAVE="${KEY}"`;
    const { container } = wrap(<CodeBlock language="shell" code={code} />);
    const status = container.querySelector("[aria-live=polite]")!;
    expect(status.textContent).toBe("");
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Copiar código em Terminal" }));
    });
    expect(writeText).toHaveBeenCalledWith(code);
    expect(status.textContent).toBe(texts.copied);
    act(() => void vi.advanceTimersByTime(3000));
    expect(status.textContent).toBe("");
  });

  it("sem área de transferência, avisa e seleciona o trecho", async () => {
    clipboard(vi.fn().mockRejectedValue(new Error("negado")));
    wrap(<CodeBlock language="curl" code="curl https://exemplo.org" />);
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Copiar código em curl" }));
    });
    expect(screen.getByText(texts.copyFailed)).toBeTruthy();
    expect(window.getSelection()?.toString()).toBe("curl https://exemplo.org");
  });

  it("mostra a linguagem e deixa o código alcançável pelo teclado", () => {
    wrap(<CodeBlock language="python" code="print(1)" />);
    expect(screen.getByText(texts.languages.python)).toBeTruthy();
    expect(screen.getByRole("group", { name: "Código em Python" }).getAttribute("tabindex")).toBe("0");
  });
});

const SAMPLES: CodeSample[] = [
  { language: "curl", code: "a" },
  { language: "python", code: "b" },
  { language: "r", code: "c" },
  { language: "powerquery", code: "d" },
];
const selected = () => screen.getAllByRole("tab").find((tab) => tab.getAttribute("aria-selected") === "true")!;
const press = (key: string) => fireEvent.keyDown(selected(), { key });

describe("CodeTabs", () => {
  it("setas, Home e End trocam a aba, movem o foco e dão a volta", () => {
    wrap(<CodeTabs label="Exemplos" samples={SAMPLES} />);
    const expectTab = (name: string) => {
      expect(selected().textContent).toBe(name);
      expect(document.activeElement).toBe(selected());
    };
    expect(selected().textContent).toBe("curl");
    press("ArrowRight");
    expectTab("Python");
    press("End");
    expectTab("Power Query M");
    press("ArrowRight");
    expectTab("curl");
    press("ArrowLeft");
    expectTab("Power Query M");
    press("Home");
    expectTab("curl");
  });

  it("só a aba escolhida entra na ordem de tabulação e liga o painel visível", () => {
    wrap(<CodeTabs label="Exemplos" samples={SAMPLES} />);
    fireEvent.click(screen.getByRole("tab", { name: "R" }));
    expect(screen.getAllByRole("tab").map((tab) => tab.getAttribute("tabindex"))).toEqual(["-1", "-1", "0", "-1"]);
    const panel = screen.getByRole("tabpanel");
    expect(panel.id).toBe(selected().getAttribute("aria-controls"));
    expect(panel.getAttribute("aria-labelledby")).toBe(selected().id);
  });

  it("lembra a escolha na sessão e a aplica a todos os grupos da página", () => {
    wrap(
      <>
        <CodeTabs label="Um" samples={SAMPLES} />
        <CodeTabs label="Dois" samples={SAMPLES} />
      </>,
    );
    fireEvent.click(within(screen.getByRole("tablist", { name: "Um" })).getByRole("tab", { name: "Python" }));
    expect(window.sessionStorage.getItem(LANGUAGE_STORAGE_KEY)).toBe("python");
    expect(within(screen.getByRole("tablist", { name: "Dois" })).getByRole("tab", { name: "Python" }).getAttribute("aria-selected")).toBe("true");
    cleanup();
    wrap(<CodeTabs label="Um" samples={SAMPLES} />);
    expect(selected().textContent).toBe("Python");
  });

  it("continua trocando quando o armazenamento é recusado", () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("negado");
    });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("negado");
    });
    wrap(<CodeTabs label="Exemplos" samples={SAMPLES} />);
    fireEvent.click(screen.getByRole("tab", { name: "R" }));
    expect(selected().textContent).toBe("R");
  });
});

describe("Callout", () => {
  it.each(["note", "warning", "danger"] as const)("%s traz ícone e o nome do tipo em texto", (kind) => {
    wrap(<Callout kind={kind}>texto</Callout>);
    const note = screen.getByRole("note", { name: texts.callouts[kind] });
    expect(note.querySelector("svg[aria-hidden=true]")).toBeTruthy();
  });
});

describe("EndpointList", () => {
  it("agrupa as rotas com método, caminho, resumo e link", () => {
    wrap(
      <EndpointList
        groups={[
          { title: "Exemplo", routes: [{ method: "get", path: "/api/v1/release", summary: "Resumo de exemplo", href: "#exemplo" }] },
          { title: "Vazio", routes: [] },
        ]}
      />,
    );
    const group = screen.getByRole("region", { name: "Exemplo" });
    expect(within(group).getByText("GET")).toBeTruthy();
    expect(within(group).getByRole("link", { name: "/api/v1/release" }).getAttribute("href")).toBe("#exemplo");
    expect(within(group).getByText("Resumo de exemplo")).toBeTruthy();
    expect(screen.queryByText("Vazio")).toBeNull();
  });

  it("diz quando não há rotas", () => {
    wrap(<EndpointList groups={[]} />);
    expect(screen.getByText(texts.noRoutes)).toBeTruthy();
  });
});

describe("DocsLayout", () => {
  const sections = [
    { id: "um", title: "Um" },
    { id: "dois", title: "Dois" },
  ];
  const layout = (
    <DocsLayout sections={sections}>
      <section id="um">a</section>
      <section id="dois">b</section>
    </DocsLayout>
  );
  const current = () => Array.from(document.querySelectorAll("[aria-current=location]")).map((a) => a.getAttribute("href"));

  it("no HTML do servidor já há âncoras e o destaque por :target, sem depender de JavaScript", () => {
    const html = renderToString(provide(layout));
    expect(html).toContain('href="#dois"');
    expect(html).toContain('.docs-layout:not([data-spy]):has(#dois:target) .docs-toc-list a[href="#dois"]');
    expect(html).not.toContain("data-spy=");
    expect(html).not.toContain("aria-current");
  });

  it("com JavaScript, destaca a seção que chegou ao topo", () => {
    let top = 600;
    vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
      return { top: this.id === "dois" ? top : 0 } as DOMRect;
    });
    wrap(layout);
    expect(current()).toEqual(["#um", "#um"]);
    top = 40;
    act(() => void window.dispatchEvent(new Event("scroll")));
    expect(current()).toEqual(["#dois", "#dois"]);
  });

  it("fecha o sumário do celular ao escolher uma seção", () => {
    const { container } = wrap(layout);
    const details = container.querySelector("details")!;
    details.open = true;
    fireEvent.click(within(details).getByRole("link", { name: "Dois" }));
    expect(details.open).toBe(false);
  });
});
