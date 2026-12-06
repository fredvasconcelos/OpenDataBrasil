import { describe, expect, it } from "vitest";

import { footerHeight, legendLine, svgBlob } from "./download";

// ADR-0047, D8.4: a imagem do mapa leva um rodapé visível com a fonte, a legenda com a
// escala e a nota da D7 (antes, o SVG só levava a legenda num <desc> invisível).
function mapPanel(): SVGSVGElement {
  document.body.innerHTML = `
    <div class="map-panel">
      <svg viewBox="0 0 800 480" width="800" height="480"><path d="M0 0L10 10"/></svg>
      <div class="legend"><p class="legend-title">Pessoas (milhões)</p>
        <ol><li><i></i>Até 18</li><li><i></i>18 – 20</li><li><i></i>Mais de 70</li></ol>
      </div>
    </div>`;
  return document.querySelector("svg") as SVGSVGElement;
}

describe("imagem do mapa (D8.4)", () => {
  it("lê a legenda do painel com a escala do título", () => {
    expect(legendLine(mapPanel(), "Legenda")).toBe("Legenda: Pessoas (milhões): Até 18 · 18 – 20 · Mais de 70");
  });

  it("o SVG ganha um rodapé visível e cresce para caber nele", async () => {
    const lines = ["População · Brasil · T4 2025 · Fonte: IBGE", "Legenda: Pessoas (milhões): Até 18", "Valores abreviados para leitura."];
    const text = await svgBlob(mapPanel(), lines).text();
    expect(text).toContain(`viewBox="0 0 800 ${480 + footerHeight(lines)}"`);
    expect(text).toContain('class="odbr-image-footer"');
    for (const line of lines) expect(text).toContain(`>${line}</text>`);
  });

  it("linha vazia (sem nota) não vira texto no rodapé", async () => {
    const text = await svgBlob(mapPanel(), ["Fonte: IBGE", ""]).text();
    expect(text.match(/<text /g)).toHaveLength(1);
  });
});
