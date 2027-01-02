# ADR-0070 — Retenção da Bronze: capturas, backup e compressão

Estado: **aprovada pelo mantenedor em 31/12/2026, com D1–D4 como propostas (gzip, volume Bronze, disco externo a indicar, comprimir antes do backup); B0, B1, B2 e B3 executadas em 01/01/2027, B5, B6, B4 e B7 em 02/01/2027 (ver §3); D3 respondida: o E:. Ondas concluídas.**
Relacionadas: ADR-0069 (retenção da Gold), auditoria de 13/12
(`docs/relatorios/2026-12-13-auditoria-copias-armazenamento.md`, §4 e §6), proposta de
armazenamento de 13/12 (`docs/architecture/proposta-otimizacao-armazenamento-2026-12-13.md`,
§3 e §4) e CLAUDE.md §6 (Bronze) e §25.1 (backups).

## 1. Situação medida em 31/12/2026

| Onde | Tamanho | O que é | Outra cópia? |
|---|---:|---|---|
| Volume `opendatabrasil_lake_bronze` | 66,5 GB, 13.318 arquivos | Originais das fontes curadas: SIDRA (50,8 GB, 424 datasets), DATASUS FTP (13,9), CGU, MJSP, GeoFTP, SIOP, Tesouro | Sim: `backups/bronze/`, no mesmo SSD |
| `backups/bronze/` | 66 GB | Cópia idêntica do volume (13.206 arquivos com o mesmo SHA-256, auditoria §4.1) | É a cópia |
| Capturas da SIDRA integral em `data/logs/*/…/captura/t<N>/bronze/<partição>/` | **160 GB**: 15.694 `values.json`, 13.540 SHA-256 distintos | Originais das 5.213+ tabelas da SIDRA integral e dos % oficiais | **Não** |
| Área de preparação nas capturas (`captura/t<N>/lakehouse/`) | 7,3 GB | Silver e Gold isoladas de cada lote, derivadas | Derivado |
| `opendatabrasil_lake_tmp/ingestion/dbbb7a78-…` | 0,5 GB | Temporários da ingestão 4412, que falhou em 14/11 | Sim: Bronze e backup |
| Capturas repetidas (mesmo SHA em pastas diferentes) | 0,49 GB, 57 grupos | Partições capturadas duas vezes | Sim, entre elas |

**Correção em 01/01/2027.** O B0 de 31/12 só reconhecia `<lote>/captura/t<N>/bronze/`. Com o
reconhecimento ampliado (tabela direto no lote, subpastas como `staging56/` e `captura2/`, nomes
como `t2609-history`), as capturas em `data/logs` são **24.315 partições, 24.182 conteúdos
distintos e 193,3 GB**, todas com SHA conferido (inventário `b0-20270101b`). Os 33 GB a mais
(`carga-sidra-20261203`, `remessa-contratos-20261207`, `pia-produto-20261207` e uma partição da
`retomada-sidra-20261210`) também são cópia única. O registro da §2.2 foi gravado no catálogo
vivo em 01/01/2027.

Três riscos:

1. **A SIDRA integral tem uma só cópia.** São 160 GB de originais numa pasta chamada
   `logs`, fora do volume Bronze e fora do backup. Uma limpeza de logs ou uma falha
   do SSD perde dados que não voltam iguais: baixar de novo traz os valores
   revisados, não os mesmos bytes.
2. **O backup não protege contra a falha do SSD.** `backups/bronze/` e o volume estão
   no mesmo disco físico. O E: estava indisponível em 13/12 e de novo em 31/12
   ("No such device").
3. **O espaço está quase todo em JSON sem compressão.** O piloto de 13/12 reduziu
   cinco JSONs em 97,6% a 97,9%, com o SHA-256 conferido após a restauração.

## 2. Decisão proposta

### 2.1. Princípios

- **Um original nunca é eliminado** enquanto não houver duas cópias verificadas em
  meios diferentes. "Dá para baixar de novo" não é motivo para apagar (§6.5 e §7.6:
  períodos antigos mudam).
- **Elimina-se só cópia e derivado:** a cópia de backup no mesmo SSD, depois que
  existir outra fora dele; os derivados de lotes já integrados; os temporários com
  original conferido.
- **Compressão só se for reversível e conferida.** O SHA-256 do conteúdo
  descompactado é o mesmo do `capture.json`. O JSON nunca é reserializado. Formatos
  já comprimidos (DBC, ZIP, Parquet) não recebem gzip.
- **Recibo nunca sai.** `capture.json`, `attempt-*.json`, `contrato.json` e
  `execution.json` ficam, mesmo quando o corpo é deduplicado ou comprimido.

### 2.2. As capturas viram Bronze canônica

1. As partições da SIDRA integral vão para o volume Bronze, em
   `ibge-sidra-integral/t<N>/<partição>/`, com `capture.json`, `attempt-*.json` e o
   corpo. O SHA-256 é conferido na origem e no destino antes de liberar a origem.
2. A migração 0008 cria o **registro de artefatos** no catálogo operacional (metadados
   mínimos do §6.3), em duas tabelas, porque uma cópia física pode atender vários recibos:
   - `operations.bronze_blob`, uma linha por conteúdo (SHA-256 do original): tamanho, forma
     guardada (`original` ou `gzip`, com SHA e bytes do arquivo guardado) e localizadores
     primário, de backup e de arquivo, com a data da última conferência;
   - `operations.bronze_capture`, uma linha por partição capturada em lote: fonte, dataset,
     lote, chave da partição, SHA do blob, `origem` (URL, instante, estado HTTP e cabeçalhos como
     o `capture.json` registrou) e a lista de recibos.
   A tabela `operations.bronze_artifact` da migração 0003 continua sendo o registro por ingestão
   do framework e não muda. As capturas em lote da SIDRA integral não passaram por
   `operations.ingestion`, e por isso ganham tabela própria.
   O comando `odb bronze registrar` ensaia o registro do inventário B0 e só grava com `--executar`.
3. Em `data/logs`, cada lote mantém um índice `captura-localizadores.json` com o
   caminho antigo, o novo e o SHA. Os recibos históricos não são reescritos.
4. `odb_ingestion.sidra_batch` e os leitores da Silver passam a achar a partição
   pelo registro, e não pelo caminho do lote. A reutilização de bytes íntegros
   (`capture_partition`) continua conferindo o SHA antes de reaproveitar.

### 2.3. Compressão a frio

1. O corpo `values.json` de uma partição de lote **integrado** vira `values.json.gz`
   (gzip do Python padrão, nível 6, sem dependência nova). O `capture.json` ganha
   `stored_as`, `stored_sha256` e `stored_bytes`. O `sha256` original não muda.
2. Uma função única `abrir_corpo(partição)` descompacta em fluxo e confere o SHA
   original. Todo leitor passa a usá-la. Nenhum leitor abre `values.json` direto.
3. Partições de lotes em captura ou sem conciliação ficam sem compressão.
4. O mesmo vale depois para os JSON do volume Bronze, por fonte, após medir: a SIDRA
   curada (50,8 GB) é candidata. O DATASUS (`.dbc`, já comprimido) fica de fora.

### 2.4. Backup em outro meio

- O destino é um disco fora do SSD interno: o HD externo E: (D3, respondida em
  02/01/2027). Por ora, a Bronze fica só na Fábrica e nesse HD.
- Com a compressão, a Bronze inteira deve caber em cerca de 15 a 25 GB (estimativa a
  confirmar no piloto). Um backup externo completo fica barato, e um segundo meio
  (outro disco) passa a ser viável sem custo de serviço.
- Cada backup tem manifesto, SHA-256 por arquivo, leitura integral após a escrita e
  um teste de restauração por fonte. Duas pastas no mesmo disco não contam como dois
  meios.

### 2.5. O que nunca fazer

- apagar original por ser re-baixável;
- trocar arquivos por symlinks ou hardlinks em silêncio;
- comprimir sem atualizar o leitor;
- apagar `backups/bronze/` antes de existir cópia verificada fora do SSD;
- tratar `data/logs` como descartável enquanto ele guardar originais.

## 3. Ondas

| Onda | O que acontece | Libera (estimado) | Condição |
|---|---|---:|---|
| B0 | Inventário e registro de artefatos em modo relatório: SHA, localizadores, lote integrado ou não | 0 | aprovação desta ADR |
| B1 | Sai o temporário da 4412; sai `captura/*/lakehouse` dos lotes integrados na `integrado/` | ≈7,8 GB | B0 sem pendência; registro da falha preservado |
| B2 | Piloto de compressão num lote: medir a taxa, ler pela Silver, conferir SHA e tempo | — | `abrir_corpo` com testes |
| B3 | Capturas promovidas ao volume Bronze e comprimidas, lote a lote | ≈150 GB | B2 aprovado; SHA conferido por partição |
| B4 | Compressão dos JSON do volume Bronze, por fonte medida | até ≈45 GB (medido: 53,3 GB) | perfil por fonte |
| B5 | Backup completo da Bronze comprimida em disco externo, com teste de restauração | — | destino disponível (D3) |
| B6 | Sai `backups/bronze/` do SSD | ≈66 GB | B5 verificado |
| B7 | Deduplicação das 57 partições repetidas, mantendo os recibos | ≈0,5 GB | registro com localizadores |

As estimativas de B3 e B4 vêm de um piloto de cinco arquivos. O B2 mede de novo antes
de qualquer promessa.

**Execução em 01/01/2027.** O **B2** comprimiu uma cópia do lote
`retomada-sidra-20261210/lote-002` (106 partições): 762,5 MB viraram 20,5 MB (−97,3 %), com
SHA-256 igual e a Silver (`parse_sidra`) idêntica nas 106. A **B3** usou o comando
`odb bronze promover`. Cada partição vai para
`/lakehouse/bronze/ibge-sidra-integral/t<N>/<chave>/` em `values.json.gz`. A origem mantém os
recibos, e o lote ganha o índice `captura-localizadores.json`, que o `abrir_corpo` segue a
partir do caminho antigo. Foram 266 lotes integrados, com tabela e períodos nos releases
vigentes: 14.056 partições promovidas e 87 repetidas, que só guardam recibos em
`recibos/<lote>/`, sem erro. Os 158,4 GB viraram 2,3 GB (−98,6 %). O inventário seguinte
conferiu os 24.182 conteúdos. Oito lotes não integrados, ou da fila da O3, ficaram sem
compressão.
Na mesma data, esses oito lotes entraram numa B3b, pelo critério do §2.3.3 (lote fechado e
conciliado, com partições integradas num release ou impedidas por decisão registrada):
10.131 promovidas, 41 repetidas e 35,4 GB que viraram 0,55 GB. As 24.315 partições ficaram no
volume.

**Execução em 02/01/2027.** A **B5** veio antes da B4, como a D4 permite quando há espaço
externo, para acabar logo com a cópia única. O comando `odb bronze backup-gravar` (V4) gravou
no E: três conjuntos em fatias tar com manifesto e SHA-256 por arquivo: o volume Bronze
(85.724 arquivos, 74,2 GB), os recibos de `data/logs` (61.783 arquivos e 3.537 links anotados,
sem os dois lotes que outra sessão capturava) e os dumps do catálogo. A releitura integral
não achou divergência, os 37.500 registros do catálogo que apontam para o volume estão no
conjunto com o mesmo SHA, e uma restauração por fonte (8 fontes) voltou conferida, com os
corpos SIDRA lidos pelo `abrir_corpo`. Os 13.206 arquivos de `backups/bronze/` (70,0 GB) têm
cópia idêntica no E:. Com a aprovação do mantenedor, a **B6** apagou essa pasta no mesmo dia
(70,0 GB), e cada original segue em dois meios: o volume no SSD e o HD externo.

Ainda em 02/01/2027, a **B4** comprimiu os JSON da SIDRA curada. O perfil por fonte mostrou
que só a `ibge-sidra` tem JSON no volume: DATASUS, CGU, GeoFTP e as demais fontes guardam
DBC, ZIP, XLSX e CSV pequenos, e ficaram de fora. Antes, a Silver (`sidra_observation`), o
inventário B0 e o `backup.sh --verify` passaram a ler pela função `abrir_artefato`, que aceita
o original ou o `<nome>.gz` ao lado e confere o SHA do catálogo; o `storage_uri` de
`operations.bronze_artifact` não mudou. O comando `odb bronze comprimir` tratou os 10.495
artefatos `stored`: 54,4 GB viraram 1,12 GB (−97,9 %), sem ausência nem divergência, e a
releitura integral e a conferência dos 13.253 artefatos `stored` do volume passaram. A forma
guardada foi registrada em `operations.bronze_blob`. Os 64 JSON em quarentena (86 MB) ficaram
como estão. O original de cada um segue no conjunto da B5 no E:.

A **B7** não tinha mais o que fazer em escala. A B3 já havia guardado só os recibos das 128
partições repetidas na mesma chave. Sobraram 5 conteúdos iguais em tabelas diferentes
(por exemplo, 6415 e 7436), 0,13 MB no total. Eles ficam como estão, porque apontar uma
tabela para a pasta de outra criaria uma indireção sem ganho (§2.5).

## 4. Decisões para o mantenedor

- **D1. Formato:** gzip do Python padrão (sem dependência nova) ou zstd (mais rápido,
  mas exige dependência nova, §28.5). Proposta: gzip.
- **D2. Destino canônico:** o volume Bronze (proposta) ou outra pasta Linux no SSD.
- **D3. Meio do backup:** o E: (hoje indisponível) ou outro disco que o mantenedor
  indicar. Sem ele, a B6 não acontece.
- **D4. Ordem:** comprimir antes de fazer o backup externo (proposta), para o backup
  ser pequeno. Ou copiar tudo antes, se houver espaço externo, para reduzir o risco
  da cópia única o quanto antes.

## 5. Consequências

- A SIDRA integral deixa de ter cópia única e sai de `data/logs`.
- O SSD pode liberar cerca de 220 GB entre B1, B3, B4 e B6, sem perder nenhum original.
- Todo leitor de corpo passa por uma função que confere o SHA, o que também detecta
  corrupção silenciosa.
- A pasta `data/logs` volta a ser de registros, como pede a proposta de 13/12.

## 6. Implementação (após o aceite, playbook `claude-planner`)

| Unidade | Tipo | Dono |
|---|---|---|
| V1 Inventário B0 em modo relatório (a migração 0008 ficou com a U1 da ADR-0069) | código | Codex |
| V2 `abrir_corpo` com conferência de SHA, uso em `sidra_batch` e nos leitores da Silver, e testes | código | Codex |
| V3 Promoção e compressão por lote com reconferência e índice de localizadores | código | Codex |
| V4 Backup externo com manifesto e teste de restauração | código | Codex |
| V5 Revisão, piloto B2, execução das ondas e runbook `docs/runbooks/retencao-bronze.md` | outro | Claude |
