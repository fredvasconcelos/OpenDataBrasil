# Página de manutenção na borda (Cloudflare Worker)

## Para que serve

As páginas `infrastructure/vitrine/maintenance/*.html` são servidas pelo Caddy.
Elas só aparecem com o servidor ligado. Quando o servidor inteiro cai, o túnel
do Cloudflare cai junto, e o visitante vê o erro 1033.

Este Worker fica na frente de `beta.opendatabrasil.org/*`:

- repassa toda requisição à origem e devolve a resposta sem mexer nela;
- se a origem não responde (exceção de rede, 502, 504 ou 520–530, sendo 530 o
  túnel sem conexão), responde 503 com a página `index.html`;
- segue as mesmas regras do bloco `(resposta-indisponivel)` do Caddyfile: a
  página HTML vai só para navegações (GET/HEAD com `Accept: text/html`, fora
  de `/odb-api/`, `/_next/` e RSC); o resto recebe JSON 503 no mesmo formato;
- o 503 da própria origem passa direto, porque é a manutenção do Caddy
  (`maintenance.sh on`), que já tem página própria;
- toda resposta de manutenção leva `x-odb-manutencao: 1`. A página consulta a
  origem a cada 60 s e recarrega sozinha quando esse cabeçalho some.

O Worker não guarda nem transforma dados (§26.2). Custo: plano gratuito do
Cloudflare (100 mil requisições por dia). É serviço proprietário na borda,
opcional e removível, como já são o DNS e o túnel (§1.2).

## Arquivos

| Arquivo | Papel |
| --- | --- |
| `index.html` | A página, autocontida: sem fonte externa, sem cookie, sem rastreador |
| `worker.js` | A lógica de repasse e de manutenção |
| `wrangler.toml` | Nome, rota e regra que embute o HTML no Worker |

## Pré-visualizar

- Local: abra `index.html` no navegador.
- Publicado, com o portal no ar: `https://beta.opendatabrasil.org/__odb/manutencao`.

## Publicar (uma vez)

Precisa de conta Cloudflare com acesso à zona `opendatabrasil.org`.

```bash
cd infrastructure/cloudflare/manutencao
npx wrangler login      # abre o navegador para autorizar
npx wrangler deploy     # publica o Worker e cria a rota
```

Depois, no painel: **Workers & Pages → odb-manutencao → Settings → Domains &
Routes**. Confira a rota `beta.opendatabrasil.org/*` e deixe o modo de falha
por limite em **Fail open**: se a cota diária acabar, o tráfego vai direto à
origem em vez de dar erro.

Sem `wrangler`, dá para criar o Worker pelo painel (**Create → Hello World**),
colar `worker.js` no editor e trocar a linha `import PAGINA ...` por
`const PAGINA = \`...\`;` com o conteúdo do `index.html`. Depois, adicione a
rota à mão.

## Atualizar a página

Edite `index.html` e rode `npx wrangler deploy` de novo.

## Quando o domínio mudar

Ao migrar para a VPS ou para o domínio raiz, troque o `pattern` em
`wrangler.toml` e publique de novo.
