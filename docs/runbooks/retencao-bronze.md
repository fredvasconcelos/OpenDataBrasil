# Runbook: retenção da Bronze (capturas SIDRA, compressão e registro)

Decisão e ondas: [ADR-0070](../adr/0070-retencao-da-bronze-capturas-backup-e-compressao.md).
Gold e releases: [gold.md](gold.md). Backup do catálogo: [backup.md](backup.md).

Este runbook cobre as capturas em lote da SIDRA integral: como inventariar, registrar no
catálogo, promover ao volume Bronze com compressão e conferir. Cobre também a compressão dos
JSON da SIDRA curada já no volume (B4, seção 7) e o backup externo (seção 6). Todos os
comandos têm ensaio por padrão e só gravam com `--executar`.

## Onde ficam as coisas

| O quê | Onde |
|---|---|
| Capturas em lote (origem) | `data/logs/<lote>/…/t<N>/bronze/<chave>/` com `capture.json`, `attempt-*.json` e, antes da promoção, `values.json` |
| Capturas promovidas | volume `lake_bronze`, em `/lakehouse/bronze/ibge-sidra-integral/t<N>/<chave>/` com `values.json.gz`, `capture.json` (com `stored_*`) e `attempt-*.json` |
| Recibos de uma chave repetida | `…/<chave>/recibos/<lote-slug>/` no destino |
| Índice do lote | `data/logs/<lote>/captura-localizadores.json` (caminho antigo → destino, SHA) |
| Registro no catálogo | `operations.bronze_blob` (um por conteúdo) e `operations.bronze_capture` (um por partição capturada), migração 0008 |
| SIDRA curada (B4) | `/lakehouse/bronze/ibge-sidra/<dataset>/<snapshot>/<nome>.json.gz`; o `storage_uri` de `operations.bronze_artifact` continua `<nome>.json`, e a forma guardada fica em `operations.bronze_blob`. A quarentena (`…/quarantine/…`) fica sem compressão |
| Backup externo (B5) | HD externo `E:` (exFAT), em `E:\OpenDataBrasil-arquivo\bronze-b5\<conjunto>\`, no WSL `/mnt/e/OpenDataBrasil-arquivo/bronze-b5/` |

`<chave>` é o `partition_sha256` da partição (o nome da pasta). `<N>` é o número da tabela,
mesmo quando a pasta de origem se chama `t8159-vars-b5b3fd55` ou `t2609-history`.

## Regras que não mudam

- **Um original nunca é perdido.** O corpo só sai da origem depois de o gzip estar gravado,
  sincronizado, relido e conferido (SHA físico e SHA original), com índice e catálogo já
  atualizados.
- **Recibos nunca saem** nem são reescritos na origem (`capture.json`, `attempt-*.json`,
  `contrato.json`, `execution.json`).
- O JSON não é reserializado: comprimem-se os bytes exatos (gzip do Python, nível 6,
  `mtime=0`, determinístico).
- Só se comprime **lote integrado** (§2.3.3). Lote em captura, sem conciliação ou da fila do
  orquestrador fica como está. Na Bronze curada, só o artefato `stored` do catálogo; DBC, ZIP,
  Parquet e a quarentena não recebem gzip.
- `data/logs` não é descartável enquanto guardar originais. A segunda cópia da Bronze fica
  no HD externo (seção 6); desde a B6 não há `backups/bronze/` no SSD. Um lote novo só deixa
  de ter cópia única quando entra num conjunto conferido no `E:`.

## Pré-requisitos

1. **Imagem com a V3.** Use `opendatabrasil/odb:orquestrador-v3-20270101` ou posterior.
   Imagens anteriores não leem corpo comprimido nem seguem o índice. Confira:
   ```bash
   docker run --rm --entrypoint odb <imagem> bronze --help   # deve listar inventario, registrar, promover
   ```
2. **Catálogo na revisão 0008** (`operations.bronze_blob` e `operations.bronze_capture`).
3. **Backup do catálogo** antes de qualquer `--executar`:
   ```bash
   docker exec <contêiner-postgres> pg_dump -U postgres -d odb -Fc > backups/catalogo-antes-<onda>-<data>/odb.dump
   ```
4. Nenhuma promoção, captura ou carga rodando nos mesmos lotes. A promoção trava o lote
   (`<lote>/.promocao.lock`), mas não sabe de outros processos que escrevam nele.

## Ambiente de execução

Os comandos precisam do volume Bronze, de `data/logs` e, para `registrar` e
`promover --executar`, do catálogo. Um modelo com `docker run` (ajuste o contêiner do
Postgres e o arquivo de ambiente, que **não** deve ser versionado nem impresso):

```bash
docker run --rm --user 1000:1000 \
  --network container:<contêiner-postgres> \
  -v "$PWD/data/logs:/logs" \
  -v opendatabrasil_lake_bronze:/lakehouse/bronze \
  -v "$PWD/docs-local/retencao:/saida" \
  --env-file <arquivo-com-ODB_PG_HOST/PORT/USER/PASSWORD/DATABASE> \
  <imagem> odb bronze <comando> …
```

- O usuário do contêiner (`1000:1000`) precisa ser dono de `data/logs` e do volume.
- Para só ler (inventário, conferência), monte `/logs` e `/lakehouse/bronze` com `:ro`.
- `registrar` e `promover` escrevem em `operations.bronze_*`: use um papel com `UPDATE`
  nessas tabelas.

## 1. Inventário (B0)

```bash
odb bronze inventario --capturas /logs --bronze /lakehouse/bronze \
  --backup /backup --saida /saida/b0-<data> --conferir-sha
```

- `--saida` precisa ser um diretório novo. São gerados `artefatos.jsonl`,
  `derivados.jsonl`, `repetidos.jsonl` e `resumo.json`.
- Com `--conferir-sha`, cada corpo é lido em fluxo e comparado ao recibo. O gzip é conferido
  pelo `abrir_corpo`. Uma divergência interrompe o inventário com código 1.
- Em `resumo.json`, as `classes` dizem o que há:

| Classe | Significado |
|---|---|
| `original_sem_segunda_copia` | original com uma cópia só (risco) |
| `original_com_backup` | original também em `backups/bronze/` (mesmo SSD: não conta como outro meio) |
| `derivado` | `lakehouse/` gerado a partir de captura (candidato à B1) |
| `repetido` | mesmo SHA em mais de um caminho |
| `promovida` | partição cuja origem ficou só com recibos; o corpo está no volume |

Uma partição promovida aparece uma vez, no volume (`lote` nulo, `stored_as: "gzip"`), com os
recibos de `recibos/*/` na lista. Na origem, só conta em `promovida`, sem bytes.

## 2. Registro no catálogo

```bash
odb bronze registrar --inventario /saida/b0-<data> --localizador /logs=data/logs            # ensaio
odb bronze registrar --inventario /saida/b0-<data> --localizador /logs=data/logs --executar
```

- O inventário precisa ter `sha_conferido` em tudo e o campo `gerado_em`.
- `--localizador PREFIXO=SUBSTITUTO` traduz o caminho do contêiner para o localizador
  gravado. Vale o prefixo mais específico. O comando é idempotente: repetir não duplica nada.
- Rode o ensaio, confira os totais e só então use `--executar`. Repetir o ensaio depois deve
  mostrar nada a inserir.

## 3. Escolher os lotes integrados

Um lote entra na promoção quando está **fechado e conciliado**: cada partição tem tabela e
períodos num release (o da vitrine, o de inserção ou um release `validated` da própria
frente), ou está impedida por decisão registrada (por exemplo, tabela que publica texto e
espera um contrato categórico). Lote em captura ou com partição sem destino decidido fica
de fora. Os
formatos de período diferem: na captura `YYYYMM` e `YYYY0Q`, no índice `YYYYMmm`, `YYYYTq` e
`YYYYSn`. Normalize antes de comparar.

- Use o campo `lote` do inventário como unidade. Subpastas como `captura-e7/`, `captura2/` e
  `staging56/` são lotes próprios, assim como `…/recuperacao472-20261212/lote-001`, que fica
  dentro de outro lote.
- Lotes do orquestrador entram quando já estão aceitos e a fila usa uma imagem com a V3
  (`--imagem` dos próximos lotes). Uma imagem anterior falha com `CorpoAusenteError` ao ler um
  corpo promovido; não lê nada errado.
- Grave o critério e a lista (`criterio.json`, `lotes.txt`) na pasta de evidências da onda.

## 4. Promover e comprimir (B3)

```bash
ARGS=$(sed 's/^/--lote /' /saida/b3-<data>/lotes.txt | paste -sd' ')
odb bronze promover --destino /lakehouse/bronze --diario /saida/b3-<data>/diario.jsonl $ARGS              # ensaio
odb bronze promover --destino /lakehouse/bronze --diario /saida/b3-<data>/diario.jsonl $ARGS --executar
```

- **Ensaio:** lê e confere cada origem e calcula o gzip, sem gravar nada (o diário só é
  escrito com `--executar`). Passe todos os lotes numa chamada só: assim as chaves repetidas
  entre lotes são contadas como `repetidas`.
- **Execução**, por partição: grava o gzip e o `capture.json` do destino, copia os recibos,
  relê e confere, atualiza o índice do lote e o catálogo, e remove o `values.json` da origem.
  Em chave repetida, não reescreve o corpo: guarda só os recibos em `recibos/<lote-slug>/`.
- A saída é um JSON com o relatório por lote e um `total`:

| Campo | Significado |
|---|---|
| `promovidas` | corpo novo gravado no volume |
| `repetidas` | chave que já estava no volume, com o mesmo SHA; só recibos |
| `ja_promovidas` | partição que já tinha sido promovida numa execução anterior (conferida de novo) |
| `de_outro_lote` | partição de um lote aninhado, deixada para a promoção desse lote |
| `bytes_originais`, `bytes_gzip` | tamanho original processado e gzip novo gravado |
| `erros` | partições recusadas (a origem fica intacta); com erro, o código de saída é 1 |

No catálogo, cada blob promovido passa a `stored_as = 'gzip'`, com `stored_sha256`,
`stored_bytes`, `locator_primary = file:///lakehouse/bronze/ibge-sidra-integral/…/values.json.gz`
e `verified_at`.

## 5. Conferir depois da promoção

1. **Novo inventário** com `--conferir-sha` (seção 1), comparado ao anterior: o conjunto de
   SHAs da `ibge-sidra-integral` deve ser o mesmo, sem nenhum faltando.
2. **Recibos:** o número de `capture.json` em `data/logs` não muda.
3. **Leitura pelo caminho antigo**, numa amostra do diário, dentro da imagem nova:
   ```python
   from pathlib import Path
   from odb_ingestion.corpo import abrir_corpo
   abrir_corpo(Path("/logs/<lote>/captura/t<N>/bronze/<chave>"), sha256_esperado="<sha>")
   ```
4. **Catálogo:** `select stored_as, count(*) from operations.bronze_blob group by 1`
   deve bater com `promovidas` somado ao que já estava promovido.
5. **Pilhas locais:** portal e API respondem (`/health`), porque não leem a Bronze.
6. Guarde `SHA256SUMS` das evidências (critério, lista, ensaio, execução, diário).

## 6. Backup externo (B5)

O segundo meio é o HD externo `E:`, fora do SSD interno. Por enquanto ficam só a Fábrica e
esse HD; o servidor doméstico não recebe cópia da Bronze. Cada conjunto é um diretório com
fatias `fatia-NNNN.tar` de até 4 GiB, `manifesto.jsonl` (nome, bytes, SHA-256 e fatia de cada
arquivo), `links.jsonl` quando há links, `resumo.json` e `SHA256SUMS`. Poucos arquivos
grandes atravessam bem o exFAT pelo WSL, que não guarda permissões nem links.

**Montar o `E:` no WSL.** O disco cai sozinho de tempos em tempos (USB ou repouso do HD):
`ls /mnt/e` responde "No such device", embora o Windows mostre o `E:` saudável. Remonte
antes de cada uso, sem senha:

```bash
sudo -n /usr/local/sbin/odb-montar-e
```

O script (dono root, em `/usr/local/sbin`) só age se a montagem estiver quebrada: tira as
montagens velhas e monta `E:` com `uid=1000,gid=1000`. A regra
`/etc/sudoers.d/odb-montar-e` libera só ele, sem argumentos; nenhuma senha fica guardada.
Instalado pelo mantenedor em 02/01/2027; para desfazer, apague os dois arquivos.

**Docker e o `E:`.** Monte a raiz, `-v /mnt/e:/e`, e use
`/e/OpenDataBrasil-arquivo/bronze-b5` dentro do contêiner. Se o disco cair enquanto um
contêiner usa um caminho, o Docker Desktop guarda uma entrada velha desse caminho e recusa o
bind depois ("error while creating mount source path … file exists"), mesmo com o WSL já
remontado. Em 02/01/2027, depois de uma segunda queda, a raiz `/mnt/e` e a subpasta
`/mnt/e/OpenDataBrasil-arquivo` ficaram presas também: conte com **nenhum** bind do `E:` até
reiniciar o Docker Desktop, o que pede o ok do mantenedor e derruba os contêineres de todas
as sessões. O caminho `/run/desktop/mnt/host/e` **não** é o HD: ele cria uma pasta vazia na
VM do Docker.

**Sem bind do `E:`: gravar pelo WSL.** O volume não é visível no WSL, mas o `E:` é. Sem
reiniciar nada:

1. Some cada arquivo do volume lendo o próprio volume (`find … | xargs sha256sum` num
   contêiner com o volume `:ro`), sem os temporários `tmp*` de uma promoção em curso.
2. Transmita exatamente esses arquivos por `tar` na saída padrão (`docker run -i … tar -cf -
   --no-recursion -T -`) para uma cópia temporária no SSD (`backups/tmp-…`) e confira a cópia
   com `sha256sum -c` contra as somas do passo 1.
3. Grave e releia o conjunto com o `.venv` do checkout (`odb bronze backup-gravar --raiz
   bronze=<cópia>` e `backup-conferir`), usando como lista esperada as somas do passo 1. A
   conferência prova que o conjunto é o volume, mesmo passando pela cópia.
4. Apague a cópia temporária.

O roteiro de 02/01/2027 está em `docs-local/retencao/b4-20270102/` (`somas-volume-pos-b4.txt`,
`esperados-pos-b4.jsonl`).

**Comandos** (imagem com a V4, código montado como na seção de ambiente, `-v /mnt/e:/e`;
abaixo, `/externo` é `/e/OpenDataBrasil-arquivo/bronze-b5`):

```bash
# ensaio: só mede
odb bronze backup-gravar --raiz bronze=/lakehouse/bronze --destino /externo --nome volume-bronze-AAAAMMDD
# grava (em <nome>.parcial, renomeia no fim; nunca sobrescreve; apaga a própria parcial se falhar)
odb bronze backup-gravar ... --executar
# relê tudo e compara com o catálogo
odb bronze backup-conferir --conjunto /externo/volume-bronze-AAAAMMDD --esperados /saida/esperados.jsonl
# restaura um prefixo num diretório vazio, conferindo o SHA de cada arquivo
odb bronze backup-restaurar --conjunto /externo/... --prefixo bronze/cgu-arquivos/ --alvo /restauracao/00
```

Para os recibos de `data/logs`, use `--raiz logs=/logs`, os `--incluir` de cada recibo
(`capture.json`, `attempt-*.json`, `captura-localizadores.json`, `plan.json`, `values.json`)
e `--registrar-links` (há pastas-apelido por link). Deixe de fora, com `--excluir
logs/<lote>`, todo lote **em captura**: o comando recusa um arquivo que muda durante a
leitura, e um lote aberto entra no conjunto seguinte, depois de fechado.

**Lista esperada.** Monte um JSONL `{"nome", "sha256"}` com o que o catálogo diz estar no
volume: `operations.bronze_blob` (`locator_primary` em `/lakehouse/bronze/`, SHA
`stored_sha256`) e, só leitura, `operations.bronze_artifact` (`storage_uri` em
`/lakehouse/bronze/`, `checksum_sha256`), trocando o prefixo `/lakehouse/bronze/` por
`bronze/`. A conferência falha se algum faltar ou divergir.

**Aceite da B5:** releitura integral sem divergência, lista esperada completa e uma
restauração por fonte, em diretório temporário, com os corpos SIDRA lidos pelo
`abrir_corpo`. Os dumps do catálogo (`backups/catalogo-*`) vão num conjunto próprio.

**B6 (feita em 02/01/2027).** Antes de apagar `backups/bronze/`, o `conferir_b6.py` das
evidências confirmou que cada arquivo tinha cópia com o mesmo SHA no conjunto do volume, e o
catálogo não tinha localizador para essa pasta. A lista dos arquivos apagados ficou em
`b6-lista-antes-remocao.tsv`.

## 7. SIDRA curada no volume (B4)

Os JSON da SIDRA curada (`ibge-sidra/`, um arquivo por partição e snapshot, do framework de
ingestão) não têm `capture.json`. A forma guardada é `<nome>.json.gz` ao lado do nome
registrado; o original sai só depois de o gzip estar gravado, sincronizado, relido e
conferido pelo SHA do catálogo.

```bash
# lista: cada artefato stored da SIDRA curada, do catálogo (só leitura)
psql … -Atc "SELECT json_build_object('storage_uri',storage_uri,'sha256',checksum_sha256,
  'bytes',file_size_bytes) FROM operations.bronze_artifact WHERE ingestion_status='stored'
  AND storage_uri LIKE 'file:///lakehouse/bronze/ibge-sidra/%' AND storage_uri LIKE '%.json'"
# ensaio (volume :ro): confere o SHA e mede o gzip em memória
odb bronze comprimir --lista /b4/lista-b4.jsonl --raiz /lakehouse/bronze
# grava .gz, remove o original e anota cada item no diário (retomável)
odb bronze comprimir --lista … --raiz /lakehouse/bronze --diario /b4/diario-b4.jsonl --executar
# conferência independente: todo artefato stored do volume, original ou .gz
odb bronze conferir-volume --lista /b4/stored-volume.sha256 --raiz /lakehouse/bronze
```

Rodar o mesmo `comprimir` de novo (sem `--executar`) dá `ja_comprimido` para cada item e é a
releitura integral. Depois, grave o diário em `operations.bronze_blob` (`stored_as = gzip`,
`stored_sha256`, `stored_bytes`, `locator_primary` com o `.gz`, `verified_at`) numa
transação, contando antes quantos SHAs já existem (em 02/01/2027, nenhum). Um
`<nome>.json.gz.parcial` que sobre de uma queda faz o comando parar: confira e apague à mão
antes de retomar. O `backup.sh --verify` usa o mesmo `conferir-volume`
([backup.md](backup.md)).

## Como os leitores acham um corpo

`abrir_artefato(caminho, sha256_esperado=…)` lê um artefato da Bronze curada: o original se
existir, senão o `<nome>.gz` ao lado, e confere o SHA-256 do catálogo. A Silver
(`sidra_observation`), o inventário B0 e o `conferir-volume` passam por ela.

`abrir_corpo(pasta)` é a única porta de leitura das capturas em lote (`sidra_batch`, Silver,
scripts de carga):

1. Há `values.json` ou `values.json.gz` na pasta: lê e confere contra o `capture.json` dela.
2. Só há recibos: sobe até 6 níveis procurando `captura-localizadores.json`, acha a entrada da
   pasta, exige o mesmo SHA do recibo e lê o destino com as mesmas conferências.

Consequências:
- A URI `…/values.json` gravada no catálogo e nos arquivos de lote continua valendo.
- No host, sem `/lakehouse/bronze`, um corpo promovido dá `CorpoAusenteError`. Leia dentro
  de um contêiner com o volume montado.

## Falhas e retomada

A promoção é retomável: rodar o mesmo comando de novo conclui o que parou, sem regravar o que
já está certo.

| Mensagem | O que fazer |
|---|---|
| `Promoção já em execução no lote …` | outra execução segura a trava; espere ou confirme que não há processo vivo |
| `SHA-256 divergente` ou `Tamanho divergente na origem …` | a origem não confere com o recibo; **não promova**. Investigue a partição (corrupção, captura interrompida) |
| `SHA-256 divergente no destino …` | já existe outro conteúdo na mesma chave; nada foi gravado. Compare os dois recibos antes de decidir |
| `Destino incompleto em …` | queda no meio de uma gravação anterior; confira o destino e rode de novo |
| `Corpo sem localizador em …` | a origem não tem corpo nem entrada no índice; o corpo está em outro lugar ou se perdeu. Procure o SHA no inventário e no catálogo |
| `Origem alterada durante a promoção …` | algo escreveu na origem durante a execução; a origem fica. Pare o outro processo e rode de novo |
| `Blob ausente ou SHA-256 do gzip divergente no catálogo …` | o SHA não foi registrado (rode a seção 2) ou o blob já aponta para outro gzip; a origem fica |
| `Localizador divergente em …` | o índice do lote não bate com o destino; não edite à mão sem comparar os SHAs |

Quando o catálogo falha depois de o índice ser gravado, a próxima execução confere o destino,
registra de novo e só então libera a origem.

**Voltar um corpo para a origem**, se for preciso, não tem comando. Dentro do contêiner:
descomprima o `values.json.gz` do destino para `values.json` na pasta de origem, confira o
SHA contra o `capture.json` e mantenha o índice e o destino. Com corpo local, o
`abrir_corpo` usa a origem primeiro.

## Rotina depois das ondas

As ondas B0 a B7 terminaram em 02/01/2027. Fica a rotina:

- lote promovido depois do último conjunto do volume no `E:` tem **cópia única** até entrar
  num conjunto novo (`volume-bronze-AAAAMMDD<letra>`), gravado e relido como na seção 6. O
  incremental grava só o que entrou desde as últimas somas e recusa se um arquivo antigo mudou
  ou sumiu: `docs-local/retencao/incremental-volume-e.sh <somas-anteriores> <letra>` (as
  somas mais recentes ficam em `docs-local/retencao/incremental-<AAAAMMDD><letra>/somas-agora.txt`).
  Se o `E:` cair na releitura ("Input/output error"), o script remonta e relê uma vez; a
  cópia temporária só sai depois da releitura conferida. Rode ao fim de cada lote da O3 que
  promova partições;
- os recibos de `data/logs` de um lote fechado entram num conjunto de recibos novo;
- a compressão (seção 7) vale para a SIDRA curada nova que entrar como `stored`.

## Histórico

| Data | Onda | Resultado | Evidências |
|---|---|---|---|
| 01/01/2027 | B0 | 24.315 partições, 24.182 conteúdos, 193,3 GB, SHA conferido; registrados no catálogo | `docs-local/retencao/b0-20270101b/` |
| 01/01/2027 | B1 | 3.838 `lakehouse/` de lotes integrados e o temporário da 4412 removidos (7,2 GB) | `docs-local/retencao/b1-20270101/` |
| 01/01/2027 | B2 | cópia do `retomada-sidra-20261210/lote-002`: 762,5 → 20,5 MB (−97,3 %), Silver idêntica | `docs-local/retencao/b2-20270101/` |
| 01/01/2027 | B3 | 266 lotes, 14.056 promovidas e 87 repetidas, 0 erro; 158,4 → 2,3 GB; inventário seguinte com os 24.182 SHAs | `docs-local/retencao/b3-20270101/`, `b0-pos-b3-20270101/` |
| 01/01/2027 | B3b | os 8 lotes restantes, pelo critério da seção 3: 10.131 promovidas e 41 repetidas, 0 erro; 35,4 → 0,55 GB. Todas as 24.315 partições ficaram no volume, com os 24.182 SHAs conferidos | `docs-local/retencao/b3b-20270101/`, `b0-pos-b3b-20270101/` |
| 02/01/2027 | órfãs | 67 `values.json` sem `capture.json` classificados; 42 repetidas removidas (119,5 MB), 25 mantidas (ver abaixo) | `docs-local/retencao/orfas-20270101/` |
| 02/01/2027 | B5 | três conjuntos no `E:`: volume Bronze (85.724 arquivos, 74,2 GB, 18 fatias, 15 min), recibos de `data/logs` (61.783 arquivos e 3.537 links, sem os dois lotes em captura) e dumps do catálogo (57 arquivos). Releitura integral sem divergência, 37.500 registros do catálogo conferidos, restauração das 8 fontes; os 13.206 arquivos de `backups/bronze/` cobertos | `docs-local/retencao/b5-20270102/` |
| 02/01/2027 | B6 | `backups/bronze/` removido do SSD (13.206 arquivos, 70,0 GB), todos com cópia idêntica no `E:`; WSL 858 → 928 GB livres | `docs-local/retencao/b5-20270102/` (`b6-*`) |
| 02/01/2027 | B4 | 10.495 JSON `stored` da SIDRA curada: 54,4 → 1,12 GB (−97,9 %), 0 ausente, 0 divergente; releitura integral e 13.253 artefatos `stored` do volume conferidos; +10.495 linhas gzip em `bronze_blob`; 64 da quarentena sem compressão. `ibge-sidra/` de 52,0 para 1,2 GB | `docs-local/retencao/b4-20270102/` |
| 02/01/2027 | B7 | encerrada sem remoção: a B3 já guardava só os recibos das 128 repetidas na mesma chave; restam 5 conteúdos iguais entre tabelas diferentes (0,13 MB), mantidos | — |
| 02/01/2027 | conjunto pós-B4 | `volume-bronze-20270102b` no `E:` pela rota do WSL (bind do `E:` preso no Docker): 86.000 arquivos, 20,95 GB, 5 fatias, conferidos contra as somas lidas no volume; cobre a Bronze comprimida e o que a O3 promoveu até então | `docs-local/retencao/b4-20270102/` |
| 02/01/2027 | incremental c | `volume-bronze-20270102c`: 2.513 arquivos (158 MB) promovidos pela O3 depois do conjunto pós-B4, conferidos; os 86.000 anteriores sem mudança | `docs-local/retencao/incremental-20270102c/` |
| 02/01/2027 | incremental d | `volume-bronze-20270102d`: 600 arquivos (39 MB) da O3, conferidos; o `E:` caiu na releitura, que foi repetida depois de remontar | `docs-local/retencao/incremental-20270102d/` |

Na B3b entraram os oito lotes que a B3 deixou de fora. São eles: `carga-sidra-20261203`, com
duas partições da 6819 impedidas por publicar texto; os cinco lotes aceitos do orquestrador;
`remessa-contratos-20261207/captura-e6`, com uma partição da 9044 impedida por publicar
"Sim/Não"; e `pia-produto-20261207/captura2`, com a 10476 de 2024 no release `6ec0608a`, que
está `validated`.

Depois da B3b restaram em `data/logs` 67 `values.json` sem `capture.json` (121 MB). São
capturas que pararam antes do recibo: o capturador baixou o corpo, mas recusou a partição ou
foi interrompido. O inventário não as conta. A pasta de cada uma tem o nome da chave da
partição, e 48 guardam um `attempt-*.json` com URL e SHA. Em 02/01/2027 cada uma foi
classificada:

| Grupo | Quantidade | Bytes | Decisão |
|---|---|---|---|
| Repetida | 42 | 119,5 MB | conteúdo idêntico ao de outra partição já comprimida no volume e registrada no catálogo (`gzip`). Conferida byte a byte pelo `abrir_corpo` duas vezes, a segunda logo antes da remoção. O `values.json` foi removido e o `attempt-*.json` ficou |
| Sem dado | 4 | 738 B | três páginas HTML "Request Rejected" da fonte (7752, 5806 e 10476, capturadas depois em `pia-produto-20261207/captura2`) e uma resposta vazia da 9246 (recuperada em `recuperacao9246-20261212`). Ficam como registro de falha, sem promoção |
| Inédita fora por regra | 21 | 1,3 MB | cópia única, guardada como está e sem promoção. As 17 de troca de moeda (684, 685, 689 a 702 e 2386) ficam sempre fora (regra de 07/12/2026). A 10427 publica "Sim/Não" e a 8421, a 8425 e a parte "Vide categorias" da 291 têm unidade por categoria; estas quatro esperam contrato próprio |

Restam 25 `values.json` sem recibo, todos listados no manifesto. Evidências:
`docs-local/retencao/orfas-20270101/` (`orfas.jsonl`, `conferencia-antes-remocao.json`,
`remocao.jsonl`, `SHA256SUMS`).
