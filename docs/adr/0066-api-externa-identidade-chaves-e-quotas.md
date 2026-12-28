# ADR-0066: API externa: identidade, chaves de API, quotas e administração

- **Data:** 27/12/2026.
- **Estado:** aceita pelo mantenedor em 27/12/2026 (etapa 2 da estratégia de BI e API
  externa). Itens marcados como **pendente** aguardam decisão própria.
- **Relacionadas:** ADR-0025 (Fábrica e Vitrine), ADR-0027 (métricas sem IP nem cookie),
  ADR-0031 (pessoas físicas das contas), ADR-0065 (pacote BI); relatório
  `docs/relatorios/2026-12-13-viabilidade-api-externa.md` (ops), seções 5 a 8.

## Contexto

A API do portal responde sem credencial, com limite por IP e por processo. Para abrir
consultas a scripts, BI e, depois, a um servidor MCP, é preciso saber quem consulta,
limitar por cliente e por serviço, revogar quem abusa e ter um contato para mudanças de
contrato. O MCP remoto exige OAuth 2.1 desde o início, então a identidade não pode ser
uma tabela caseira que depois teria de ser trocada.

## Decisão

1. **Serviço separado `api-externa`.** Mesma imagem da API, com `ODB_API_MODE=externa`,
   limites próprios de CPU, memória e DuckDB e a mesma Gold em leitura. Hostname
   `api.opendatabrasil.org` pelo túnel existente, sem portas novas. A API do portal
   continua anônima, com limite menor que o da API com chave.
2. **Identidade no Keycloak** (Apache 2.0), com banco próprio no PostgreSQL. Ele cuida
   de cadastro, senha, verificação de e-mail, recuperação, bloqueio por força bruta e
   OAuth 2.1 com PKCE. Nenhuma senha é guardada por código do projeto. A configuração do
   realm é versionada e importada por script (reprodutível, §26.2).
3. **Chaves pessoais de API** para scripts e BI, emitidas para a conta logada:
   - formato `odb_<prefixo de 8>_<segredo de 32 bytes em base64url>`;
   - guardado só o SHA-256 do segredo e o prefixo; a chave aparece uma única vez;
   - validade de 12 meses, várias por conta, cada uma revogável;
   - aceitas só em `Authorization: Bearer`, nunca na URL.
4. **Banco separado `odb_access`** (como o `odb_metrics` da ADR-0027), com papel
   próprio. Guarda contas (o `sub` do Keycloak, e-mail só para contato operacional,
   plano, aceite dos termos), chaves, consumo diário agregado e trilha de auditoria. O
   catálogo continua só leitura para a API.
5. **Quotas e limites** num único ponto, a `api-externa`, com contadores em **Valkey**
   (BSD), que valem para todos os processos:
   - por chave: requisições por minuto, requisições e linhas por dia;
   - global do serviço: requisições por minuto e por dia;
   - uma consulta cara por vez, com fila curta e `429`/`503` com `Retry-After`;
   - página de até 10 mil linhas e 5 MB; paginação por cursor assinado com o release.
   Os valores ficam em configuração; os do piloto (relatório de 13/12, seção 4) são o
   ponto de partida (aprovados pelo mantenedor em 27/12/2026).
6. **Página de administração** de contas, chaves e quotas, para o mantenedor:
   - acessível só pela rede local ou por túnel SSH, **nunca pelo túnel da Cloudflare**;
     o console de administração do Keycloak segue a mesma regra;
   - login no Keycloak com papel de administrador e segundo fator (TOTP);
   - cada ação (criar, suspender, revogar, mudar plano) gravada na auditoria;
   - a CLI `odb api-clients` faz o mesmo, para scripts e para quando a página cair.
7. **Fora da API externa:** rotas de pessoas físicas das contas (ADR-0031) e datasets
   em `requires_review` (§23.1). Respostas sempre com `release_id`, licença por
   dataset e cabeçalhos de quota.
   - **Revisto em 27/12/2026 pelo mantenedor:** as contas públicas, inclusive os
     favorecidos pessoa física (nome e CPF mascarado como a CGU publica), entram na API
     externa e no pacote de BI. Valem as salvaguardas da ADR-0031 §5, o cabeçalho
     `X-ODB-Aviso` nas respostas com pessoa física e a seção 8 dos termos de uso. O
     risco V8 do relatório de 13/12 (listas completas de PF por paginação) fica aceito,
     mitigado pelas quotas, pela chave identificada e pelos termos.
8. **E-mail do cadastro (decidido em 27/12/2026):** SMTP do próprio portal
   (`portal@opendatabrasil.org`). O realm aceita cadastro com e-mail verificado e
   recuperação de senha; a conta no `odb_access` nasce no primeiro acesso, com o plano
   `ODB_API_EXTERNA_SIGNUP_PLAN` (vazio = só convidados, como antes).
9. **Termos de uso:** `TERMOS-DE-USO.md`, versão 1.0 de 27/12/2026, publicado em
   `/termos`. Criar chave exige o aceite da versão vigente
   (`ODB_API_EXTERNA_TERMS_VERSION`).

## Ordem de implementação

| Passo | Conteúdo |
|---|---|
| **E1** | Correções que valem também para o portal: limitador compartilhado (Valkey) e sem a limpeza total dos baldes; temporário do DuckDB em disco; chave do cache sem parâmetros desconhecidos; teto do `offset`; limite do corpo no proxy do portal e no Caddy; `/healthz` leve no portal |
| **E4b** | Keycloak no Compose (perfil próprio), realm versionado, banco `odb_access` com migrações, CLI `odb api-clients` |
| **E4c** | Modo `externa`: dependência de chave, quotas em Valkey, cabeçalhos, exclusões, OpenAPI próprio; página "Minhas chaves" para o usuário logado |
| **E4d** | Página de administração local com login de administrador e TOTP |
| **E2** | Ensaio de carga com a guarda térmica, depois da troca da memória do servidor |

Nada é aberto ao público antes da homologação doméstica (§26.2).

## Consequências e limites

- O Keycloak custa de 0,5 a 1 GiB de RAM no servidor doméstico.
- Uma chave gravada num arquivo do Power BI compartilhado vaza; por isso a revogação
  precisa ser simples e a chave pode ter plano só de leitura.
- O Valkey é mais um serviço na rede interna; sem ele, o limitador cai para o limite por
  processo (com aviso no log), nunca para "sem limite".
- O pedido estruturado (E4a do relatório) continua sendo o contrato futuro comum de API,
  MCP e vistas de BI; a v1 da `api-externa` usa os contratos atuais.

## Andamento

- 27/12/2026: ADR escrita; E1 em implementação.
- 27/12/2026: E1 feita, sem implantação na beta. Itens do relatório de 13/12:
  - V1: `SharedRateLimiter` em Valkey 9.2.2, com janela fixa por minuto. Se o Valkey falhar,
    usa o balde local por 30 s, com aviso no log. O balde local descarta o cliente menos
    recente, em vez de limpar tudo. IPv6 é agrupado por /64.
  - V2: o temporário do DuckDB foi para um volume em disco, com teto de 4 GB e limpeza a cada
    partida.
  - V3: OpenTelemetry 1.45.2/0.66b2 (CVE-2026-126360). O CI ganhou o job `audit`, com
    pip-audit 2.10.1 e `npm audit --omit=dev --audit-level=high`.
  - V5: a chave do cache só usa os parâmetros que a rota declara, ordenados por nome.
  - V6: o `offset` tem teto de 100.000, tanto no `POST /query` quanto na tabela.
  - V7: o corpo do POST tem limite de 64 KB, no proxy do portal (413) e no Caddy.
  - V9: o portal ganhou o `/healthz` leve, usado pelos healthchecks.
  - Testes: 657 de API, contrato e CLI; 300 do portal; teste real com Valkey. Medidas no
    Caddy: 413 para corpo grande, com ou sem `chunked`.
- 27/12/2026: E4b feita, sem implantação. Componentes:
  - bancos `keycloak` e `odb_access` (script `03-access-database.sh`, idempotente), com
    os papéis `odb_keycloak`, `odb_access_admin` e `odb_access_api`;
  - migração `0001` do `odb_access`, com histórico Alembic próprio:
    - `account`, `api_key` (prefixo + SHA-256 do segredo), `usage_daily` e
      `audit_event`;
    - a auditoria só aceita acréscimo, garantido por gatilho;
    - permissões por coluna: o admin não reescreve segredo, prefixo nem e-mail e não apaga
      nada; o api só lê chaves, marca o último uso e soma o consumo;
  - módulo `odb_catalog.api_access`: chaves, planos, `AccessAdmin` e `KeyVerifier` (este
    último para a E4c);
  - CLI `odb api-clients` (`migrar`, `contas`, `chaves`, `auditoria`, `planos`);
  - planos em `configs/api_externa/planos.toml`, com os números do piloto
    (**pendente**: aprovação);
  - Keycloak 26.8.4 no perfil `identidade` da Vitrine, só em `127.0.0.1:8180` e com o
    realm `odb` versionado:
    - sem cadastro aberto, com bloqueio por força bruta e senha de 12 ou mais caracteres;
    - cliente público `odb-portal` só com código + PKCE S256 e URI de retorno exata;
  - backup `backup-access.sh`, deploy e runbook `docs/runbooks/api-externa-identidade.md`.
- **Exceção à regra dos 14 dias (ADR-0002):** Keycloak 26.8.4, de 21/12/2026.
  - A 26.8.2, última com mais de 14 dias, tem falhas corrigidas na 26.8.3 e na 26.8.4 que
    atingem o que este realm usa:
    - PKCE obrigatório por cliente contornável (CVE-2026-125652);
    - TOTP obrigatório contornável (CVE-2026-133221 e CVE-2026-114438);
    - lista de URIs de retorno contornável (CVE-2026-118425).
  - É uma correção dentro da série estável. Não vai a servidor antes de 04/01/2027,
    quando completa 14 dias.
- Testes da E4b:
  - 16 testes unitários e 18 de integração no Postgres da imagem do projeto (fluxo
    completo, recusas, permissões, auditoria só de acréscimo);
  - CLI de ponta a ponta;
  - Keycloak real:
    - realm importado com as opções acima;
    - pedido sem PKCE recusado e URI de retorno alheia com 400;
    - porta só em 127.0.0.1;
    - healthcheck do Compose;
    - reinício sem reimportar;
    - cerca de 680 MiB de memória.
- O TOTP obrigatório para o papel `odb-admin` do realm `odb` entra com a página de
  administração (E4d). Até lá, o administrador do realm master cadastra o TOTP na
  primeira entrada (runbook).
- 27/12/2026: E4c feita, sem implantação. Componentes:
  - modo `externa` da API (`ODB_API_MODE=externa`), no serviço `api-externa` do perfil
    `identidade`:
    - chave pessoal no `Authorization: Bearer`; chave na URL dá 400 e some do log;
    - antes da autenticação, teto por IP (120 por minuto e 20 respostas 401 em 10
      minutos); depois, as quotas do plano da chave; o teto global só conta os pedidos que
      passam nas quotas da chave;
    - cabeçalhos `RateLimit-*`, `X-ODB-Quota-Day-Remaining` e `X-ODB-Rows-Day-Remaining`;
      linhas contadas por pedido e consumo diário no `usage_daily`;
    - resposta acima do teto de bytes dá 413, salvo a exportação;
    - OpenAPI próprio (`tests/contracts/openapi-externa.json`); o do portal não mudou;
    - só catálogo, território, KPI e consulta; ficam fora as rotas de contas públicas,
      de métricas e de navegação do portal, e o catálogo mostra só datasets
      `public_authorized`;
    - sem cache de respostas nem OpenTelemetry nesse modo;
    - autosserviço (`/conta/*` da API) com o token do Keycloak, validado pelo `userinfo`
      e pelo `azp`, sem biblioteca JWT nova;
  - migração `0002` do `odb_access`: ações `conta_vinculada` e `termos_aceitos` na
    auditoria e as permissões do autosserviço;
  - borda: rede `externa` só entre Caddy, `api-externa` e Keycloak; bloco do host
    `api.opendatabrasil.org` com API, `/health` e as telas do realm `odb`; console e realm
    `master` com 404; log sem IP e sem a query do retorno OIDC;
  - portal: página "Minhas chaves" (`/conta`, DS 2.28.0), com código + PKCE S256 no
    servidor, sessão em cookie cifrado (AES-GCM, chave por HKDF, `__Host-` em HTTPS) e
    desligada até `ODB_IDENTITY_ENABLED=true`.
- Fora da v1 da E4c:
  - **contas públicas** (dados de pessoas físicas, como o Portal da Transparência) ficam
    fora do modo `externa` até a decisão sobre esses dados no BI;
  - **paginação por cursor**: segue o `offset` com teto de 100.000;
  - **termos de uso**: `ODB_API_EXTERNA_TERMS_VERSION` vazio; sem texto aprovado, a página
    não pede aceite.
- Limites conhecidos: a revogação ou suspensão pela CLI leva até 30 s para valer (cache da
  verificação de chaves); pedidos simultâneos já admitidos podem terminar a autenticação
  depois de o IP atingir o teto de 401.
- Testes da E4c: 1.380 unitários e de contrato; 26 de integração no Postgres 17; Valkey
  real; 352 do portal; borda com o Caddy fixado (`check_api_externa.py`, log sem código
  OIDC); fluxo de login no navegador contra o Keycloak real.
- 27/12/2026: decisões do mantenedor: quotas do piloto aprovadas; SMTP do portal para o
  cadastro; contas públicas com pessoas físicas na API externa e no BI; termos de uso a
  redigir. E4d feita, sem implantação. Componentes:
  - modo `admin` da API (`ODB_API_MODE=admin`, serviço `access-admin-api` só na rede
    `admin`): rotas `/api/v1/admin/*` (contas, situação, plano, chaves, uso, planos,
    auditoria), token do cliente `odb-admin` validado por introspecção com o cliente
    confidencial `odb-admin-api`; exige `active`, `azp`, papel `odb-admin` e `acr = otp`;
    ator da auditoria `admin:<usuário>`; contrato `tests/contracts/openapi-admin.json`;
  - realm: SMTP por variáveis `ODB_KC_SMTP_*`, cadastro com e-mail verificado,
    recuperação de senha, mapa LoA `{"senha":1,"otp":2}` e ACR mínimo `otp` no cliente
    `odb-admin` (TOTP obrigatório, configurado no primeiro login);
  - cadastro aberto: migração `0003` do `odb_access` (ação `conta_criada_autosservico` e
    `INSERT` restrito ao `odb_access_api`); sem e-mail verificado, 403
    `email_nao_verificado`;
  - contas públicas na API externa, com `X-ODB-Aviso` nas respostas com pessoa física, e
    exportação `GET /api/v1/contas/export?format=bi` (contrato
    `odb-export-bi-contas/1.0.0`), também no portal ("Exportar para BI");
  - portal: administração em `/admin` só no serviço `portal-admin`
    (`127.0.0.1:3002`, fora do Caddy, `ODB_PORTAL_ADMIN_ENABLED=true`), cadastro em
    `/conta`, termos em `/termos` (DS 2.29.0);
  - termos de uso 1.0 em `TERMOS-DE-USO.md`.
- Testes da E4d: 1.440 unitários e de contrato; 33 de integração no Postgres 17; 395 do
  portal; Keycloak 26.8.4 real com SMTP falso: e-mail de verificação, TOTP obrigatório no
  `odb-admin` (`acr = otp`), `acr = senha` no `odb-portal` e introspecção com papel e
  `azp`. O fluxo completo (portal-admin → admin-api → Keycloak) fica para a homologação.
- 28/12/2026: E2 parada antes da carga (a memória do servidor continua corrompendo o cache
  depois da troca de 16/12). A conformidade rodou numa pilha local com o release da beta:
  sem erro real; 429 e 503 sempre com `Retry-After`; saldos diários coerentes. O fluxo de
  cadastro, e-mail, termos e chave passou num navegador automático. No Keycloak 26.8 a
  senha é pedida depois do clique no link do e-mail, não na tela de cadastro.
- 28/12/2026: `/indicators` e `/indicators/tree` davam 413 na API externa (35 mil
  indicadores e 763 mil nós passam do teto de 5 MB) e a árvore era cortada em silêncio em
  50 mil nós. As duas rotas ganharam `limit`, `offset` e o total em `X-Total-Count`; a
  árvore ganhou `parent` (só os filhos diretos). Sem `limit`, a API externa entrega a
  primeira página (1.000 indicadores ou 5.000 nós); o portal continua como antes (todos os
  indicadores e até 50 mil nós), agora com o total no cabeçalho.

## Adendo (28/12/2026): documentação interativa

Na Vitrine, o Swagger UI da API externa fica só em `api.opendatabrasil.org/docs`.
A própria API serve a versão 5.36.0, sem CDN, script embutido ou validador remoto.
O Caddy aplica a política de segurança de conteúdo (CSP) à página, aos arquivos e
ao contrato. Scripts e conexões ficam restritos à mesma origem. Apenas os estilos
admitem conteúdo embutido. A interface não persiste credenciais entre sessões.

A leitura de `/docs`, dos três arquivos em `/docs/static/` e de `/openapi.json`
dispensa autenticação. Esses pedidos contam no limite por IP e ficam fora das
quotas por chave e dos contadores globais de consultas. Só o CSS e os dois
scripts recebem cache público de sete dias.

Ao executar uma operação pelo Swagger, valem as mesmas regras da chamada direta.
O OpenAPI identifica a chave pessoal pelo esquema Bearer `chave` e o token de
autosserviço pelo esquema `keycloak`. A rota `/health` continua pública.
