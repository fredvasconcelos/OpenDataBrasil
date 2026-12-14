import { readFileSync } from "node:fs";
import path from "node:path";

import { describe, expect, it } from "vitest";

import { parseBlocks, parseDevlog, parseInline, parseRoadmap, parseSections } from "./markdown";

describe("documentos do projeto (ADR-0049)", () => {
  it("interpreta negrito, código e links sem HTML", () => {
    expect(parseInline("**Chave:** `abc` e [Apoie](https://apoia.se/x) <b>x</b>")).toEqual([
      { kind: "strong", text: "Chave:" },
      { kind: "text", text: " " },
      { kind: "code", text: "abc" },
      { kind: "text", text: " e " },
      { kind: "link", text: "Apoie", href: "https://apoia.se/x" },
      { kind: "text", text: " <b>x</b>" },
    ]);
  });

  it("lê listas com um nível de aninhamento e ignora tabelas", () => {
    const blocks = parseBlocks("- **A — B**\n  - um\n  - dois\n\n| x | y |\n|---|---|\n\nTexto\ncontinua.");
    expect(blocks).toEqual([
      { kind: "list", items: [{ text: "**A — B**", children: ["um", "dois"] }] },
      { kind: "paragraph", text: "Texto continua." },
    ]);
  });

  it("junta as linhas de continuação de itens e subitens quebrados", () => {
    const blocks = parseBlocks("- Acesse os dicionários junto às fontes do painel e a\n  ficha do recebedor.\n  - Sub item\n    continua.\n- Outro.");
    expect(blocks).toEqual([
      {
        kind: "list",
        items: [
          { text: "Acesse os dicionários junto às fontes do painel e a ficha do recebedor.", children: ["Sub item continua."] },
          { text: "Outro.", children: [] },
        ],
      },
    ]);
  });

    it("separa as fases do roadmap e para na seção de apoio", () => {
    const md = "# Roadmap\n\nMeta.\n\n- **Dez/2026 — Preparar**\n  - Fechar escopo.\n\n## Como apoiar\n\n- [x](https://y)\n";
    expect(parseRoadmap(md)).toEqual({
      title: "Roadmap",
      intro: ["Meta."],
      phases: [{ period: "Dez/2026", title: "Preparar", items: ["Fechar escopo."] }],
    });
  });

  it("lê as entradas do Dev Log com a situação do título ou da linha Situação", () => {
    const md = [
      "# Dev Log",
      "",
      "Introdução.",
      "",
      "## 05/12/2026 — Catálogo — em teste local",
      "",
      "- Item A.",
      "",
      "## 27/11/2026 — Beta",
      "",
      "**Situação: Publicado na beta.**",
      "",
      "- Item B.",
      "",
      "## 26/11/2026 — Candidata",
      "",
      "**Situação: Candidata validada; publicação na beta pendente.**",
      "",
      "## 22/11/2026 — Painel",
      "",
      "**Situação: Disponível na beta.**",
      "",
      "- Item C.",
      "",
      "## 20/11/2026 — Recortes — em validação local",
      "",
      "**Publicado na beta em 14/12/2026.**",
      "",
      "- Item D.",
      "",
      "## 19/11/2026 — Piloto",
      "",
      "**Situação: Amostras em avaliação, sem indicadores disponíveis no portal.**",
      "",
      "## 18/11/2026 — Exportação",
      "",
      "**Situação: Validada localmente; ainda não disponível na beta.**",
    ].join("\n");
    const log = parseDevlog(md);
    expect(log.intro).toEqual(["Introdução."]);
    expect(log.entries.map((e) => [e.iso, e.title, e.status, e.kind])).toEqual([
      ["2026-12-05", "Catálogo", "em teste local", "development"],
      ["2026-11-27", "Beta", "Publicado na beta", "published"],
      ["2026-11-26", "Candidata", "Candidata validada; publicação na beta pendente", "development"],
      ["2026-11-22", "Painel", "Disponível na beta", "published"],
      ["2026-11-20", "Recortes", "em validação local", "published"],
      ["2026-11-19", "Piloto", "Amostras em avaliação, sem indicadores disponíveis no portal", "development"],
      ["2026-11-18", "Exportação", "Validada localmente; ainda não disponível na beta", "development"],
    ]);
    expect(log.entries[1]?.items).toEqual(["Item B."]);
    // A publicação posterior não apaga a situação do registro nem vira nota.
    expect(log.entries[4]?.publication).toBe("Publicado na beta em 14/12/2026");
    expect(log.entries[4]?.notes).toEqual([]);
    expect(log.entries[4]?.items).toEqual(["Item D."]);
    expect(log.entries[0]?.publication).toBeNull();
  });

  it("lê seções simples (Colaboradores)", () => {
    const doc = parseSections("# Colaboradores\n\nIntro.\n\n## Mantenedor\n\n- **Nome**: papel\n\n## Apoiadores\n\nEm breve.\n");
    expect(doc).toEqual({
      title: "Colaboradores",
      intro: ["Intro."],
      sections: [
        { heading: "Mantenedor", paragraphs: [], items: ["**Nome**: papel"] },
        { heading: "Apoiadores", paragraphs: ["Em breve."], items: [] },
      ],
    });
  });

  it("lê o DEVLOG.md real sem frases soltas", () => {
    const md = readFileSync(path.join(process.cwd(), "..", "..", "DEVLOG.md"), "utf8");
    const log = parseDevlog(md);
    expect(log.entries.length).toBe((md.match(/^## \d{2}\/\d{2}\/\d{4} — /gm) ?? []).length);
    expect(log.intro.length).toBe(1);
    expect(log.entries.every((e) => e.items.length > 0 || e.notes.length > 0)).toBe(true);
  });
});
