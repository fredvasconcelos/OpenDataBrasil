import { type Inline, parseInline } from "@/lib/markdown";

/**
 * Texto dos documentos do projeto com negrito, código e links (lib/markdown). Links externos
 * abrem em nova aba; caminhos do repositório (ex.: apps/portal/…) viram texto, porque não
 * existem no portal.
 */
export function RichText({ text }: { text: string }) {
  return <>{parseInline(text).map((part, i) => render(part, i))}</>;
}

function render(part: Inline, key: number) {
  if (part.kind === "strong") return <strong key={key}>{part.text}</strong>;
  if (part.kind === "code") return <code key={key}>{part.text}</code>;
  if (part.kind === "link") {
    if (/^https?:\/\//.test(part.href)) {
      return (
        <a key={key} href={part.href} target="_blank" rel="noopener noreferrer">
          {part.text}
        </a>
      );
    }
    if (part.href.startsWith("/")) {
      return (
        <a key={key} href={part.href}>
          {part.text}
        </a>
      );
    }
    return <span key={key}>{part.text}</span>;
  }
  return <span key={key}>{part.text}</span>;
}
