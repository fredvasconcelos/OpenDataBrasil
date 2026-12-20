# Runbook — orquestrador da inserção (`odb orquestrar`)

Decisões em [ADR-0061](../adr/0061-orquestrador-de-insercao.md) e
[ADR-0062](../adr/0062-integracao-incremental-da-gold.md).

## Ler uma execução

Cada execução tem uma pasta própria com `relatorio.md`, `relatorio.json`, `estado.json`,
`erros.jsonl` e `evidencias/<etapa>/`. A decisão se toma pelo relatório e pelos erros:

```bash
odb orquestrar status <pasta>   # veredito, etapas e checagens; sai com 1 se não passou
odb orquestrar erros <pasta>    # um erro por linha: pendente ou resolvido na retomada
```

Para **retomar**, repita o comando que iniciou a execução, com a mesma pasta. As etapas já
concluídas com as mesmas entradas e o mesmo código são puladas.

## Imagem

A imagem `opendatabrasil/odb` (alvo `runtime` de `infrastructure/docker/Dockerfile`) traz
o orquestrador, a CLI e os scripts `.py` de `infrastructure/scripts`, todos em `/app`. O
padrão de `--codigo-pacote` é `/app`: o release sai da mesma versão de código da imagem
(ADR-0061, item 10). Para reproduzir um release antigo, use a imagem dele, ou a árvore
dele em `--codigo-pacote`. A versão vai em `ODB_CODE_VERSION`, pelo `--build-arg`.

```bash
docker build -f infrastructure/docker/Dockerfile --target runtime \
  --build-arg ODB_CODE_VERSION=<versão> -t opendatabrasil/odb:<etiqueta> .
docker run --rm ... opendatabrasil/odb:<etiqueta> odb orquestrar reproduzir --pasta ... --estado-pg
```

## Estado no PostgreSQL de operação

Com `--estado-pg`, o perfil grava o estado também em `operations.orchestration_run`,
`_step`, `_check` e `_error` (migração 0006), com o papel `odb_pipeline` e as variáveis
`ODB_PG_*`.

- A pasta continua completa. O banco recebe o mesmo conteúdo a cada gravação, numa só
  transação, e a sincronização pode ser repetida sem efeito.
- **Abertura estrita:** sem banco, a execução não começa.
- **Falha no meio:** a execução segue. A falha fica em `estado.json` (`estado_pg`) e no
  relatório, e o espelho para.
- Para restaurar ou carregar execuções antigas:

```bash
odb orquestrar sincronizar <pasta> [<pasta> ...]   # confere etapas, checagens e erros
```

Consultas úteis:

```sql
-- Últimas execuções
SELECT run_id, profile, status, stopped_at, finished_at - started_at AS duracao
FROM operations.orchestration_run ORDER BY started_at DESC LIMIT 10;

-- Checagens que não passaram, em todas as execuções
SELECT run_id, step_id, check_id, result, message
FROM operations.orchestration_check WHERE result <> 'pass' ORDER BY run_id, position;

-- Erros por classe e ação (só acréscimo; "resolvido" é calculado pelo relatório)
SELECT error_class, action, count(*) FROM operations.orchestration_error GROUP BY 1, 2;
```

O leitor público (`odb_reader`) não lê o schema `operations`.

## Regras de operação

- A QA (E9) usa só a revisão própria, em 127.0.0.1:3020/8020. Nada é ativado.
- Um PostgreSQL restaurado de dump não traz as concessões dos papéis. Antes de usá-lo,
  replique as do catálogo vivo (USAGE nos schemas e SELECT/INSERT/UPDATE nas tabelas).
- Sem rearmar atores antigos e sem apagar volumes; os contêineres de teste levam `--rm`.
