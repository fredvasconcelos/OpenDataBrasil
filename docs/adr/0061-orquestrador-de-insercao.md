# ADR-0061 — Orquestrador da inserção de dados

Estado: proposta de 20/12/2026; escopo e decisões D-O1 a D-O8 aprovados pelo
mantenedor no plano; implementação pendente (fases O1–O6).

## Contexto

Cada remessa de dados percorre o mesmo caminho: fila, triagem de notas, lotes,
captura, Silver e Gold isoladas, remessa, integração, pacote do catálogo, QA e
revisão. Hoje esse caminho é executado por scripts copiados a cada remessa. Neles só
mudam o rótulo, o release base e as contagens esperadas, que são digitadas.
O encadeamento é feito por arquivos de estado com espera ativa e por agentes que
reconstroem o contexto a cada sessão. Isso já causou falhas de dependência,
retomadas manuais (`_r2`, `_r3`) e scripts de QA gerados por substituição de texto.

## Decisão

1. Um orquestrador próprio, `odb orquestrar`, versionado no produto e executado no
   worker Docker desta máquina. Ele é um processo, não um agente: não depende de
   sessão de LLM, e o agente só lê o relatório.
2. Etapas fixas por perfil de fonte (perfil SIDRA primeiro). O núcleo não contém
   regra de fonte (§3.3). Cada etapa declara entradas e saídas com hash, parâmetros
   derivados, limites de recursos e se usa rede. Se as entradas e o código da etapa
   forem iguais, a etapa é pulada, e `retomar` continua da etapa que falhou. O hash
   inclui o módulo que define a etapa: uma correção nunca reaproveita resultado antigo.
   Um parâmetro não informado não entra no hash.
3. **Nenhuma contagem digitada.** Os valores esperados são calculados a partir da base
   e do acréscimo e depois conferidos.
4. Registro de checagens com id estável e severidade. Um aviso só passa se estiver
   em `configs/orchestration/avisos-conhecidos.toml`, com motivo e data.
5. Estado no PostgreSQL de operação (schema `operations`), com espelho em JSON por
   execução. Um lock por fonte. Na O2: migração 0006 (`orchestration_run`, `_step`,
   `_check` e `_error`) e a opção `--estado-pg`. A abertura do espelho é estrita, e uma
   falha no meio não derruba a execução: fica no relatório, e
   `odb orquestrar sincronizar` refaz o banco a partir da pasta.
6. Saída fixa: `relatorio.md` (veredito, números, tabelas, checagens, fila de
   decisões, recursos), `relatorio.json` e `erros.jsonl`, com classe e ação por erro.
7. Reação por classe:
   - **fonte (403/405/429):** para a captura, sem repetição nem contorno;
   - **infraestrutura:** uma única repetição, e só de etapa sem rede e idempotente;
   - **dado:** a tabela vai para quarentena;
   - **contrato ou decisão:** a tabela vai para a fila de decisões. Nos dois últimos
     casos, o restante do lote segue (§7.5).
8. Autonomia limitada. Pode capturar dentro de um contrato existente, integrar,
   empacotar e trocar **só** a porta de revisão própria (3020/8020). Nunca ativa
   release, nunca faz push, nunca publica na beta, nunca apaga dados ou volumes,
   nunca cria regra estatística ou contrato. **O aceite é por remessa**: a
   remessa seguinte não começa antes do aceite da anterior.
9. Notas oficiais são decididas por classe de texto (hash) e valem para todas as
   tabelas com o mesmo texto.
10. **Um release, uma versão de código.** Os artefatos de catálogo (junção dos
    catálogos, portal, índice, navegação, famílias e camadas) são gravados pelos
    scripts da árvore de código do release, chamados em subprocesso, e lidos pelo
    mesmo código. O SHA-256 de cada script entra no hash da etapa. Na O2, um
    `portal.json` gravado com modelos mais novos foi recusado pelos modelos da
    remessa.
11. Sem framework de orquestração externo. Execução local; um executor remoto
    só entraria por ADR própria.
12. **A QA (E9) roda contra a revisão própria**, nunca contra 3000/8000. A candidata
    fica em 127.0.0.1:3020/8020, e a API de referência só na rede interna. As
    consultas HTTP e o navegador rodam em contêineres nessa rede. As exportações são
    conferidas contra a Gold nos quatro formatos, e cada versão Delta citada nos
    metadados deve ser a do manifesto do release.

## Consequências

- Os scripts históricos de cada remessa passam a ser só evidência e não voltam a
  ser executados.
- O orquestrador substitui a pendência `odb atualizar` da ADR-0015.
- A integração deixa de copiar a Gold inteira (ADR-0062).
- Segunda fonte: Sinesp, no mesmo núcleo.

## Validação exigida

- O1: reprodução da remessa 024d sem rede e sem gravar na Gold oficial, com os mesmos
  números.
- O2: manifestos iguais, testes, Ruff e mypy.
- O3: um lote real sem intervenção entre `executar` e o relatório.
