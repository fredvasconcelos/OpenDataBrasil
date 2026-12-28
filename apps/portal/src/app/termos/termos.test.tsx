import { cleanup, render, screen } from "@testing-library/react";
import { createTranslator } from "next-intl";
import { afterEach, describe, expect, it, vi } from "vitest";

import messages from "../../../messages/pt-BR.json";
import TermosPage from "./page";

const doc = vi.hoisted(() => ({ read: vi.fn() }));
vi.mock("next-intl/server", () => ({
  getTranslations: async (namespace: "termos") => createTranslator({ locale: "pt-BR", messages, namespace }),
}));
vi.mock("@/lib/projectDocs", () => ({ readProjectDoc: doc.read, docOnGithub: () => null }));

// Texto falso: o TERMOS-DE-USO.md verdadeiro é escrito à parte.
const FIXTURE = `# Termos de uso de teste

Versão: 0.0 — 01/01/2000

## 1. Primeira seção

Parágrafo com **negrito** e um [link](https://exemplo.org)
quebrado em duas linhas. <script>alert(1)</script>

- item um
  - subitem
`;

afterEach(cleanup);

describe("/termos", () => {
  it("renderiza títulos, versão, listas e links do Markdown, sem HTML", async () => {
    doc.read.mockResolvedValue(FIXTURE);
    const { container } = render(await TermosPage());
    expect(doc.read).toHaveBeenCalledWith("TERMOS-DE-USO.md");
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Termos de uso de teste");
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    expect(screen.getByRole("heading", { level: 2, name: "1. Primeira seção" })).toBeTruthy();
    expect(screen.getByText("Versão: 0.0 — 01/01/2000")).toBeTruthy();
    expect(screen.getByRole("link", { name: "link" }).getAttribute("href")).toBe("https://exemplo.org");
    expect(screen.getByText("subitem")).toBeTruthy();
    expect(container.querySelector("script")).toBeNull();
  });

  it("sem o arquivo, diz que o texto não está disponível", async () => {
    doc.read.mockResolvedValue(null);
    render(await TermosPage());
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe(messages.termos.title);
    expect(screen.getByText(messages.termos.unavailable)).toBeTruthy();
  });
});
