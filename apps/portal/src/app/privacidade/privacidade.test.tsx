import { cleanup, render, screen } from "@testing-library/react";
import { createTranslator } from "next-intl";
import { afterEach, describe, expect, it, vi } from "vitest";

import messages from "../../../messages/pt-BR.json";
import PrivacidadePage, { generateMetadata } from "./page";

const doc = vi.hoisted(() => ({ read: vi.fn() }));
vi.mock("next-intl/server", () => ({
  getTranslations: async (namespace: "privacidade") => createTranslator({ locale: "pt-BR", messages, namespace }),
}));
vi.mock("@/lib/projectDocs", () => ({ readProjectDoc: doc.read, docOnGithub: () => null }));

// Texto falso: o POLITICA-DE-PRIVACIDADE.md verdadeiro é escrito à parte.
const FIXTURE = `# Política de privacidade de teste

Versão: 0.0 — 01/01/2000

## 1. Primeira seção

Parágrafo com **negrito** e um [link](https://exemplo.org)
quebrado em duas linhas. <script>alert(1)</script>

- item um
  - subitem
`;

afterEach(cleanup);

describe("/privacidade", () => {
  it("usa os metadados traduzidos da política de privacidade", async () => {
    await expect(generateMetadata()).resolves.toEqual({
      title: messages.privacidade.metaTitle,
      description: messages.privacidade.description,
    });
  });

  it("renderiza títulos, versão, listas e links do Markdown, sem HTML", async () => {
    doc.read.mockResolvedValue(FIXTURE);
    const { container } = render(await PrivacidadePage());
    expect(doc.read).toHaveBeenCalledWith("POLITICA-DE-PRIVACIDADE.md");
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Política de privacidade de teste");
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    expect(screen.getByRole("heading", { level: 2, name: "1. Primeira seção" })).toBeTruthy();
    expect(screen.getByText("Versão: 0.0 — 01/01/2000")).toBeTruthy();
    expect(screen.getByRole("link", { name: "link" }).getAttribute("href")).toBe("https://exemplo.org");
    expect(screen.getByText("subitem")).toBeTruthy();
    expect(container.querySelector("script")).toBeNull();
  });

  it("sem o arquivo, diz que o texto não está disponível", async () => {
    doc.read.mockResolvedValue(null);
    render(await PrivacidadePage());
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe(messages.privacidade.title);
    expect(screen.getByText(messages.privacidade.unavailable)).toBeTruthy();
  });
});
