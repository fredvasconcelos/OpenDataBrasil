// V9 (relatório de 13/12/2026): verificação de saúde leve do Compose. A página inicial é
// dinâmica e chama três rotas da API; usada a cada 10 s, era ~90% dos spans e falhava sob
// carga. Esta rota só confirma que o servidor do Next.js responde.
export const dynamic = "force-dynamic";

export function GET(): Response {
  return new Response("ok", { status: 200, headers: { "Cache-Control": "no-store", "Content-Type": "text/plain; charset=utf-8" } });
}
