// Worker de borda do Open Data Brasil: repassa toda requisição à origem
// (túnel Cloudflare → Caddy da Vitrine) e, quando a origem não responde,
// entrega a página de manutenção guardada no próprio Worker.
//
// Regras, as mesmas do bloco (resposta-indisponivel) do Caddyfile:
// - só navegações HTML (GET/HEAD com Accept text/html, fora de /odb-api/,
//   /_next/ e RSC) recebem a página; o resto recebe JSON 503;
// - o 503 da própria origem passa direto: é a manutenção do Caddy, que
//   já tem página própria;
// - o Worker não guarda nem transforma dados; só decide entre repassar a
//   resposta da origem e responder que ela está fora do ar.

import PAGINA from "./index.html";

// 502/504: gateway; 520–530: erros de origem do Cloudflare
// (530 acompanha o erro 1033, túnel sem conexão).
function origemFalhou(status) {
  return status === 502 || status === 504 || (status >= 520 && status <= 530);
}

function ehNavegacao(request, url) {
  if (request.method !== "GET" && request.method !== "HEAD") return false;
  if (!(request.headers.get("Accept") || "").includes("text/html")) return false;
  if (url.pathname.startsWith("/odb-api/") || url.pathname.startsWith("/_next/")) return false;
  if (request.headers.get("RSC") === "1") return false;
  return true;
}

const CABECALHOS_COMUNS = {
  "Cache-Control": "no-store",
  "Retry-After": "120",
  "X-Robots-Tag": "noindex",
  "x-odb-manutencao": "1",
};

const JSON_INDISPONIVEL = JSON.stringify({
  error: {
    code: "service_unavailable",
    message: "O portal está temporariamente indisponível. Tente novamente em alguns minutos.",
  },
});

function respostaManutencao(request, url, status = 503) {
  const html = ehNavegacao(request, url);
  const corpo = request.method === "HEAD" ? null : html ? PAGINA : JSON_INDISPONIVEL;
  return new Response(corpo, {
    status,
    headers: {
      ...CABECALHOS_COMUNS,
      "Content-Type": html ? "text/html; charset=utf-8" : "application/json",
    },
  });
}

export default {
  async fetch(request) {
    const url = new URL(request.url);

    // Pré-visualização com o portal no ar (status 200 para o navegador mostrar).
    if (url.pathname === "/__odb/manutencao") {
      return new Response(PAGINA, {
        headers: { "Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store", "X-Robots-Tag": "noindex" },
      });
    }

    let resposta;
    try {
      resposta = await fetch(request);
    } catch {
      return respostaManutencao(request, url);
    }
    if (origemFalhou(resposta.status)) return respostaManutencao(request, url);
    return resposta;
  },
};
