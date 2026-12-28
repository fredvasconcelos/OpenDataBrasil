// Leitura dos documentos públicos do projeto (ROADMAP.md, DEVLOG.md, COLABORADORES.md) para
// as páginas Roadmap, Linha do tempo e Colaboradores (ADR-0049). Os Markdown publicados no
// GitHub são a fonte única: aqui só se interpreta o subconjunto que eles usam (títulos,
// parágrafos, listas com um nível de aninhamento, **negrito**, `código` e [links](url)),
// sem HTML e sem dependência nova. Funções puras.

export type Inline =
  | { kind: "text"; text: string }
  | { kind: "strong"; text: string }
  | { kind: "code"; text: string }
  | { kind: "link"; text: string; href: string };

const INLINE = /\*\*(.+?)\*\*|`([^`]+)`|\[([^\]]+)\]\(([^)\s]+)\)/g;

/** Negrito, código e links; o resto é texto puro (nunca HTML). */
export function parseInline(text: string): Inline[] {
  const out: Inline[] = [];
  let last = 0;
  for (const m of text.matchAll(INLINE)) {
    const at = m.index ?? 0;
    if (at > last) out.push({ kind: "text", text: text.slice(last, at) });
    if (m[1] !== undefined) out.push({ kind: "strong", text: m[1] });
    else if (m[2] !== undefined) out.push({ kind: "code", text: m[2] });
    else out.push({ kind: "link", text: m[3] ?? "", href: m[4] ?? "" });
    last = at + m[0].length;
  }
  if (last < text.length) out.push({ kind: "text", text: text.slice(last) });
  return out;
}

export interface ListItem {
  text: string;
  children: string[];
}

export type Block =
  | { kind: "heading"; level: number; text: string }
  | { kind: "paragraph"; text: string }
  | { kind: "list"; items: ListItem[] };

/** Títulos, parágrafos e listas (um nível de aninhamento). Tabelas e imagens são ignoradas. */
export function parseBlocks(md: string): Block[] {
  const blocks: Block[] = [];
  let paragraph: string[] = [];
  let list: ListItem[] | null = null;
  // Linha recuada logo após um item continua o item (ou o subitem) quebrado em várias linhas.
  let lastWasChild = false;
  const flush = () => {
    if (paragraph.length) blocks.push({ kind: "paragraph", text: paragraph.join(" ") });
    paragraph = [];
  };
  const closeList = () => {
    if (list) blocks.push({ kind: "list", items: list });
    list = null;
  };
  for (const raw of md.replace(/\r\n/g, "\n").split("\n")) {
    const line = raw.trimEnd();
    const heading = /^(#{1,6})\s+(.*)$/.exec(line);
    const item = /^-\s+(.*)$/.exec(line);
    const child = /^\s{2,}-\s+(.*)$/.exec(line);
    const continuation = /^\s{2,}(\S.*)$/.exec(line);
    if (heading) {
      flush();
      closeList();
      blocks.push({ kind: "heading", level: heading[1]!.length, text: heading[2]!.trim() });
    } else if (child && list) {
      list.at(-1)?.children.push(child[1]!.trim());
      lastWasChild = true;
    } else if (item) {
      flush();
      list ??= [];
      list.push({ text: item[1]!.trim(), children: [] });
      lastWasChild = false;
    } else if (continuation && list && !paragraph.length) {
      const last = list.at(-1);
      if (last && lastWasChild && last.children.length) {
        last.children[last.children.length - 1] += ` ${continuation[1]!.trim()}`;
      } else if (last) {
        last.text += ` ${continuation[1]!.trim()}`;
      }
    } else if (!line.trim()) {
      flush();
    } else if (/^\|/.test(line.trim()) || /^!\[/.test(line.trim())) {
      flush();
    } else {
      closeList();
      paragraph.push(line.trim());
    }
  }
  flush();
  closeList();
  return blocks;
}

export interface RoadmapPhase {
  period: string;
  title: string;
  items: string[];
}

export interface Roadmap {
  title: string;
  intro: string[];
  phases: RoadmapPhase[];
}

/** Fases do ROADMAP.md: itens "**Período — Título**" com subitens. Para antes de "## …". */
export function parseRoadmap(md: string): Roadmap {
  const blocks = parseBlocks(md);
  const title = blocks.find((b) => b.kind === "heading" && b.level === 1);
  const intro: string[] = [];
  const phases: RoadmapPhase[] = [];
  for (const b of blocks) {
    if (b.kind === "heading" && b.level === 2) break;
    if (b.kind === "paragraph") intro.push(b.text);
    if (b.kind === "list") {
      for (const it of b.items) {
        const m = /^\*\*(.+?)\s+—\s+(.+?)\*\*$/.exec(it.text);
        phases.push({ period: m ? m[1]!.trim() : "", title: m ? m[2]!.trim() : it.text, items: it.children });
      }
    }
  }
  return { title: title?.kind === "heading" ? title.text : "", intro, phases };
}

export type DevlogStatus = "published" | "development";

export interface DevlogEntry {
  date: string;
  /** Data em ISO (AAAA-MM-DD), para o <time>. */
  iso: string;
  title: string;
  /** Situação na data do registro (sufixo do título ou "**Situação: …**"). */
  status: string | null;
  kind: DevlogStatus;
  /**
   * Publicação posterior ao registro ("**Publicado na beta em DD/MM/AAAA.**"): o texto,
   * sem o negrito e o ponto final. A situação do registro continua preservada.
   */
  publication: string | null;
  items: string[];
  notes: string[];
}

export interface Devlog {
  title: string;
  intro: string[];
  entries: DevlogEntry[];
}

const ENTRY = /^(\d{2})\/(\d{2})\/(\d{4})\s+—\s+(.+)$/;
const PUBLICATION = /^\*\*(Publicad[oa] (?:na beta|no portal)(?: em \d{2}\/\d{2}\/\d{4})?)\.?\*\*$/i;

/** A situação diz que a entrada já está ao alcance do público (beta ou portal). */
export function isPublishedStatus(status: string | null): boolean {
  if (!status) return false;
  if (/pendente|sem publica|ainda n[ãa]o|n[ãa]o dispon/i.test(status)) return false;
  return /\b(publicad[oa]|dispon[íi]vel)\b/i.test(status);
}

/**
 * Entradas do DEVLOG.md ("## DD/MM/AAAA — Título[ — situação]"), da mais nova para a mais
 * antiga, como no arquivo. A situação vem do sufixo do título ou da linha
 * "**Situação: …**", e vale para a data do registro. Conta como disponível ao público a
 * entrada cuja situação diz publicado ou disponível (sem pendência) ou que tem a linha de
 * publicação posterior "**Publicado na beta[ em DD/MM/AAAA].**".
 */
export function parseDevlog(md: string): Devlog {
  const blocks = parseBlocks(md);
  const title = blocks.find((b) => b.kind === "heading" && b.level === 1);
  const intro: string[] = [];
  const entries: DevlogEntry[] = [];
  let current: DevlogEntry | null = null;
  for (const b of blocks) {
    if (b.kind === "heading" && b.level === 2) {
      const m = ENTRY.exec(b.text);
      if (!m) {
        current = null;
        continue;
      }
      const parts = m[4]!.split(/\s+—\s+/);
      const suffix = parts.length > 1 ? parts.pop()! : null;
      current = {
        date: `${m[1]}/${m[2]}/${m[3]}`,
        iso: `${m[3]}-${m[2]}-${m[1]}`,
        title: parts.join(" — "),
        status: suffix,
        kind: "development",
        publication: null,
        items: [],
        notes: [],
      };
      entries.push(current);
    } else if (b.kind === "paragraph") {
      const situation = /^\*\*Situação:\s*(.+?)\*\*$/.exec(b.text);
      const publication = PUBLICATION.exec(b.text);
      if (current && situation) current.status = situation[1]!.replace(/\.$/, "");
      else if (current && publication) current.publication = publication[1]!;
      else if (current && !current.items.length) current.notes.push(b.text);
      else intro.push(b.text);
    } else if (b.kind === "list" && current) {
      current.items.push(...b.items.map((i) => i.text));
    }
  }
  for (const e of entries) e.kind = e.publication || isPublishedStatus(e.status) ? "published" : "development";
  return { title: title?.kind === "heading" ? title.text : "", intro, entries };
}

export interface DocSection {
  heading: string;
  paragraphs: string[];
  items: string[];
}

export interface SimpleDoc {
  title: string;
  intro: string[];
  sections: DocSection[];
}

/** Documento por seções "## …" com parágrafos e listas (COLABORADORES.md). */
export function parseSections(md: string): SimpleDoc {
  const doc: SimpleDoc = { title: "", intro: [], sections: [] };
  let current: DocSection | null = null;
  for (const b of parseBlocks(md)) {
    if (b.kind === "heading" && b.level === 1) doc.title = b.text;
    else if (b.kind === "heading") {
      current = { heading: b.text, paragraphs: [], items: [] };
      doc.sections.push(current);
    } else if (b.kind === "paragraph") (current ? current.paragraphs : doc.intro).push(b.text);
    else if (b.kind === "list") (current ? current.items : doc.intro).push(...b.items.map((i) => i.text));
  }
  return doc;
}
