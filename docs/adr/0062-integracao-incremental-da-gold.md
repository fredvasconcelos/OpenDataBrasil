# ADR-0062 — Integração incremental da Gold

Estado: aprovada pelo mantenedor em 20/12/2026, com a consolidação inicial (D-I1) e o
confronto integral periódico (D-I2). Reprodução da remessa 024d aprovada na fase O1;
a adoção na operação começa na O2.
Emenda 1 (29/12/2026, plano D, D10): manutenção física dentro do E7, sem VACUUM.

## Contexto

Para acrescentar uma remessa, a integração atual cria uma Gold integrada nova e
completa. O processo:

- copia byte a byte todos os arquivos de `indicator_observation` da base;
- relê e regrava cada arquivo da base para igualar o tipo físico das strings;
- recria o log Delta com estatísticas da tabela inteira;
- relê os 31,9 milhões de linhas de `dim_breakdown`;
- refaz um confronto integral.

Numa remessa de 99.186 células sobre 525,9 milhões de observações, isso levou o
pico de memória a 20,8 GiB, perto da guarda de 22 GiB. Cada remessa também deixou
uma cópia de cerca de 4,2 GB: são 30 cópias, somando 105,5 GB. O custo cresce com a
base, não com o acréscimo, e cada fonte tem seu próprio integrador.

## Decisão proposta

1. **Uma tabela integrada permanente por tabela lógica** (`indicator_observation`,
   `dim_breakdown`, dimensões), numa raiz única da Gold. Ela nasce de uma
   consolidação inicial, a última cópia completa, a partir do release vigente.
2. **Cada remessa é um commit Delta novo** nessas tabelas. O release fixa a versão no
   manifesto, como já se faz (`delta_scan(uri, version => n)`). O release anterior
   continua legível na versão dele.
3. **Fatos só por acréscimo.** O commit de uma remessa nova só pode conter ações
   `add`. Uma revisão oficial de dados já publicados (por exemplo, um mês do Sinesp)
   só pode remover arquivos das partições que a remessa declara, e o orquestrador
   confere isso no log.
4. **As remessas gravam no tipo físico da tabela integrada.** Converte-se só o
   acréscimo, nunca a base.
5. **Provas proporcionais ao acréscimo:**
   - retenção da base: os arquivos da versão anterior estão contidos na nova, lido
     no log;
   - contagens: base + acréscimo, pelas estatísticas do log;
   - disjunção: as partições e os ids novos não existem na base, conferido pelo log
     e pelas dimensões;
   - conteúdo: confronto integral só das partições novas;
   - recortes: busca das chaves novas, com filtro empurrado ao leitor.
6. **Confronto integral periódico** da tabela inteira: a cada cinco remessas e
   sempre antes de levar um release à beta ou à produção.
7. **Sem `VACUUM` nas tabelas integradas** enquanto houver release registrado que
   dependa das versões antigas. Retenção e limpeza seguem política própria (§17.3).
8. **Uma só operação de acréscimo para todas as fontes** (SIDRA, Sinesp e as
   próximas).

## Alternativas consideradas

- **Manter a cópia integral por remessa:** é simples, mas a memória e o disco
  crescem com a base e a guarda de 22 GiB já está no limite.
- **Processar no Databricks Free Edition:** a Gold teria que ir e voltar a cada
  remessa, as cotas não são publicadas, o uso é "não comercial" e não há SLA. A
  decisão do mantenedor de 20/12/2026 é manter tudo nesta máquina.
- **Tabelas por remessa ligadas só pelo manifesto, sem tabela integrada:** dispensa
  qualquer escrita, mas multiplica as referências por consulta. Hoje o manifesto já
  tem milhares de tabelas, e isso pioraria a abertura e a consulta do DuckDB.

## Consequências

- Integrar passa a custar o tamanho da remessa. Meta: pico menor que 4 GiB e
  nenhuma cópia nova da base.
- O `combinar` e o integrador do Sinesp convergem para a operação de acréscimo.
- As 30 cópias existentes não são removidas por esta ADR. A retenção delas segue a
  auditoria de espaço de 13/12/2026 e depende de decisão própria.
- O protocolo Delta continua reader 1 / writer 2, sem recursos novos.

## Validação exigida

- Prova mínima (feita): o append gera um commit só com `add`; a versão anterior
  está contida na nova; o DuckDB lê a v0 e a v1 com as contagens corretas; as linhas
  novas saem do log (delta-rs 1.6.6, Polars 1.44.2, DuckDB 1.5.6).
- O1: reproduzir a remessa 024d pelo acréscimo e comparar o conteúdo com a
  integração por cópia (EXCEPT ALL nos dois sentidos). Medir memória, tempo e
  tamanho do log. Ler pela API as duas versões.
- Testes de regressão: o release anterior continua igual depois do commit novo, e
  um commit com `remove` fora das partições declaradas é recusado.

## Resultado da O1 (20/12/2026)

A remessa 024d foi reproduzida sobre a base 023d pelo acréscimo, com 28 checagens
aprovadas e nenhuma falha:

- mesmas 525.949.234 observações e mesmos 7.728 datasets, contados pelo DuckDB na
  versão fixada;
- mesmos 9.928 caminhos de arquivo; 9.925 com os mesmos bytes. Nos outros 3, o método
  antigo tinha regravado o arquivo da base; o conteúdo é igual;
- as 1.964 chaves novas de recortes têm o mesmo conteúdo da referência;
- a versão anterior continua legível e intacta.

Por remessa, a integração caiu de 440 s para 2,1 s e de 12,18 GiB para 0,87 GiB de RSS,
sem nenhuma cópia nova da base. A consolidação inicial (uma única vez) levou 8,3 s.

## Resultado da O2, integração completa (20/12/2026)

A reprodução passou a cobrir toda a integração da 024d: observações e recortes por
acréscimo, as nove dimensões pequenas, os oito `fact_onda_t*`, o manifesto do release,
o confronto do acréscimo, os pares D-3 e o confronto integral. Foram 118 checagens
aprovadas, nenhuma falha e nenhum erro:

- as dimensões pequenas saíram iguais às da referência, linha a linha e na mesma ordem,
  com as mesmas contagens e a mesma resolução das raízes de `dim_indicator_node`;
- os fatos nativos têm o mesmo hash de árvore;
- o manifesto tem as mesmas 7.743 tabelas na mesma ordem; as 7.724 herdadas da base
  têm URI, versão, contrato e qualidade idênticos;
- os pares D-3 e os dois arquivos de pares são iguais byte a byte;
- o confronto integral dá os mesmos números da verificação da referência.

Por remessa, a integração completa levou 4,5 s, com no máximo 1,56 GiB de RSS. O
confronto integral levou 188 s e 11,24 GiB, como o da cópia (161 s e 11,13 GiB), e
por isso só roda nos marcos do item 6.

O catálogo e o registro também foram reproduzidos, num PostgreSQL descartável
restaurado do dump anterior à 024d. Os catálogos nativos foram unidos e os metadados
da remessa importados numa só transação. O release registrado como `validated` ficou
igual ao da referência: as mesmas 7.743 tabelas, 34 pass, 1 warn D-3 conhecido e 0
fail, as mesmas 35 checagens do build e as mesmas linhas por tabela. Nada foi ativado.

**Precisão do item 3.** As dimensões pequenas não são fatos. Elas são unidas pela regra
de `odb_modeling.integracao`, que é a mesma do `combinar`, e gravadas como versão nova
(`overwrite`) só quando mudam. Isso é necessário porque um indicador já existente que
recebe coordenadas novas tem a linha ampliada em `dim_indicator` (níveis, períodos e
contagem). A versão anterior continua legível e é conferida depois de cada gravação.

## Emenda 1 — manutenção física no E7 (29/12/2026)

Aprovada pelo mantenedor com o plano D10 (`docs/architecture/plano-desempenho-portal.md`, §7.7,
no repositório de operação). A integração por acréscimo faz o número de arquivos crescer a cada
remessa. No 0c475f08, a `dim_breakdown` tinha 99 arquivos sem ordem, e uma faixa de recortes
lia em mediana 18 deles. O fato tinha 9.928 arquivos em 7.728 partições.

**Decisão.** O E7 ganha a etapa `manter_layout`, entre os acréscimos e o manifesto:

1. **Fato:** `optimize.compact` só nas partições `dataset_id` que a remessa acrescentou, a cada
   remessa. Sem partição acrescentada, não há commit.
2. **`dim_breakdown`:** `optimize.z_order(["breakdown_key"])` da tabela inteira, só quando
   pedido com `--ordenar-recortes`. O uso é na remessa do confronto integral (item 6), ou seja,
   a cada cinco remessas e antes de beta ou produção. O z-order reescreve a tabela inteira, e,
   sem VACUUM, cada execução soma esse volume ao disco e ao pacote da beta.
3. **Tamanho alvo** de 64 MiB por arquivo e **limite de 8 GiB de memória** antes do spill
   (`--layout-target-size` e `--layout-max-spill-size`). Sem limite, o z-order dos 31,9 M recortes
   chegou a 26,6 GB de RSS.
4. **O manifesto fixa a versão de saída** da etapa, e não mais `base + 1`. Cada remessa passa a
   gerar até dois commits por tabela: o acréscimo e, se houver, a manutenção. O
   confronto integral (D-I2) recebe as versões fixadas de cada release (`--versao-integrada`)
   em vez de presumir versões consecutivas.
5. **Checagens da etapa:** o commit novo é `OPTIMIZE`, com ações `add` e `remove` só com
   `dataChange=false`; a contagem de linhas não muda; o protocolo e as features da tabela não
   mudam. O commit leva no `commitInfo` uma marca (`odbManterLayout`) com o hash do código da
   etapa e as versões de entrada. Uma retomada reaproveita o commit com a marca certa e recusa
   qualquer outro.
6. **Sem `VACUUM` e sem limpeza de log** (`cleanup_expired_logs=False`). Os arquivos removidos
   pelo `OPTIMIZE` continuam no disco e servem às versões dos releases anteriores (item 7).
7. `--sem-manter-layout` desliga a etapa e volta ao comportamento anterior.

**Precisão dos itens 2, 3 e 5.** "Cada remessa é um commit" passa a valer para o acréscimo. O
commit de manutenção vem depois dele e não muda dados. As provas de retenção da base e de
"só `add`" valem para o commit do acréscimo. O commit de manutenção tem provas próprias:
conteúdo e contagem iguais aos da versão do acréscimo e `dataChange=false`.

**Validação (D10.4, 29/12/2026).** A prova foi feita em cópias por hardlink da Gold local
428d9652, com a Gold original intacta. As evidências estão em `data/logs/d10-4-20261229/`, no
repositório de operação.

| | `dim_breakdown` (`z_order`) | fato (`compact`, todas as partições com >1 arquivo) |
|---|---|---|
| Arquivos | 99 → 5 (1,15 GB → 305 MB) | 9.936 → 7.729 (−22%) |
| Tempo e RSS | 49 s e 8,6 GB (spill 8 GiB) | 68 s e 1,8 GB |
| Conteúdo e protocolo | iguais | iguais (582,9 M linhas) |

Uma API com a dimensão ordenada deu 357 de 358 respostas idênticas às da API atual, sem nenhuma
diferente. A única exceção é um 422 que aparece igual dos dois lados. Os testes de contrato
(`tests/contracts/delta_interop/test_optimize_interop.py`) cobrem a leitura pelo DuckDB e pelo
Polars das versões anterior e nova depois de `compact` e `z_order`.

**Consequências.** O pacote da beta fica menor: a dimensão ordenada ocupa um quarto do tamanho,
em 5 arquivos em vez de 99. O ganho no tempo de consulta é pequeno, de 4% a 8% nas medianas. O
disco cresce a cada z-order até haver política de retenção (item 7). Reparticionar o fato ficou
fora: exigiria regravar tudo, e o custo de metadados medido é de 0,03 s a 0,06 s por consulta.
