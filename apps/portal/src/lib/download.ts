// Download de arquivos gerados no navegador (exportações e imagens do mapa).
// Design System: as cores do mapa são var(--…); antes de serializar, o clone recebe
// as cores já calculadas (resolveSvgColors), e o PNG usa o fundo do tema atual.
// ADR-0047, D8.4: a imagem leva um rodapé VISÍVEL (no SVG e no PNG) com a fonte, a legenda
// com a escala e, quando houve conversão ou abreviação, a nota da D7.
import { resolveSvgColors, token } from "./theme";

const SVG_NS = "http://www.w3.org/2000/svg";
const LINE = 15;
const PAD = 8;

export function saveBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/** Altura do rodapé para as linhas dadas. */
export function footerHeight(lines: readonly string[]): number {
  return lines.length ? PAD + lines.length * LINE : 0;
}

function viewBox(svg: SVGSVGElement): [number, number, number, number] {
  const [x = 0, y = 0, w = 800, h = 480] = (svg.getAttribute("viewBox") ?? "").split(" ").map(Number);
  return [x, y, w, h];
}

export function svgBlob(svg: SVGSVGElement, caption: string | readonly string[]): Blob {
  const lines = (typeof caption === "string" ? [caption] : caption).filter(Boolean);
  const clone = svg.cloneNode(true) as SVGSVGElement;
  resolveSvgColors(svg, clone);
  clone.setAttribute("xmlns", SVG_NS);
  const note = document.createElementNS(SVG_NS, "desc");
  note.textContent = lines.join("\n");
  clone.prepend(note);
  if (lines.length) {
    const [x, y, w, h] = viewBox(svg);
    const extra = footerHeight(lines);
    clone.setAttribute("viewBox", `${x} ${y} ${w} ${h + extra}`);
    if (clone.hasAttribute("height")) clone.setAttribute("height", String(h + extra));
    const foot = document.createElementNS(SVG_NS, "g");
    foot.setAttribute("class", "odbr-image-footer");
    const bg = document.createElementNS(SVG_NS, "rect");
    bg.setAttribute("x", String(x));
    bg.setAttribute("y", String(y + h));
    bg.setAttribute("width", String(w));
    bg.setAttribute("height", String(extra));
    bg.setAttribute("fill", token("--odbr-bg-surface", "#fff"));
    foot.appendChild(bg);
    lines.forEach((line, i) => {
      const text = document.createElementNS(SVG_NS, "text");
      text.setAttribute("x", String(x + 8));
      text.setAttribute("y", String(y + h + PAD + LINE * i + 10));
      text.setAttribute("font-size", "11");
      text.setAttribute("font-weight", i === 0 ? "700" : "600");
      text.setAttribute("font-family", token("--odbr-font", "system-ui, sans-serif"));
      text.setAttribute("fill", token("--odbr-text-muted", "#555F6E"));
      text.textContent = line;
      foot.appendChild(text);
    });
    clone.appendChild(foot);
  }
  return new Blob([new XMLSerializer().serializeToString(clone)], { type: "image/svg+xml" });
}

export async function pngBlob(svg: SVGSVGElement, caption: string | readonly string[], scale = 2): Promise<Blob> {
  const lines = (typeof caption === "string" ? [caption] : caption).filter(Boolean);
  const [, , w, h] = viewBox(svg);
  const total = h + footerHeight(lines);
  // O rodapé já vem desenhado no SVG; o PNG só pinta o fundo do tema e rasteriza.
  const url = URL.createObjectURL(svgBlob(svg, lines));
  try {
    const image = new Image();
    await new Promise<void>((resolve, reject) => {
      image.onload = () => resolve();
      image.onerror = () => reject(new Error("imagem inválida"));
      image.src = url;
    });
    const canvas = document.createElement("canvas");
    canvas.width = w * scale;
    canvas.height = total * scale;
    const ctx = canvas.getContext("2d");
    if (!ctx) throw new Error("canvas indisponível");
    ctx.scale(scale, scale);
    ctx.fillStyle = token("--odbr-bg-surface", "#fff");
    ctx.fillRect(0, 0, w, total);
    ctx.drawImage(image, 0, 0, w, total);
    return await new Promise<Blob>((resolve, reject) =>
      canvas.toBlob((b) => (b ? resolve(b) : reject(new Error("falha no PNG"))), "image/png"),
    );
  } finally {
    URL.revokeObjectURL(url);
  }
}

/** Legenda do mapa como texto, lida do painel ("Pessoas (milhões): Até 18 · 18 – 20 …"). */
export function legendLine(svg: SVGSVGElement, label: string): string {
  const panel = svg.closest(".map-panel");
  const title = panel?.querySelector(".legend-title")?.textContent?.trim();
  const items = Array.from(panel?.querySelectorAll(".legend li") ?? [])
    .map((li) => li.textContent?.trim() ?? "")
    .filter(Boolean);
  return title && items.length ? `${label}: ${title}: ${items.join(" · ")}` : "";
}
