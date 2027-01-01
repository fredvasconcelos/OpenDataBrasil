# ADR-0069 — Retenção e limpeza da Gold

Estado: **aprovada pelo mantenedor em 31/12/2026 (revisão 2), com D1–D6 como propostas; nada removido ainda.**
Revisão 2: o ponto de chegada passa a ser uma **raiz única** (`integrado/`) com três
papéis, por sugestão do mantenedor; a onda R1 continua sendo o primeiro passo.
Relacionadas: ADR-0004 (publicação em duas etapas), ADR-0025 (Fábrica e Vitrine),
ADR-0062 (integração incremental e Emenda 1), ADR-0063 (pacote por acréscimo),
ADR-0070 (retenção da Bronze), auditoria de 13/12
(`docs/relatorios/2026-12-13-auditoria-copias-armazenamento.md`) e proposta de
armazenamento de 13/12 (`docs/architecture/proposta-otimizacao-armazenamento-2026-12-13.md`).
Atende a pendência da ADR-0062: "a retenção das 30 cópias segue decisão própria".

## 1. Situação medida em 31/12/2026

Volume `opendatabrasil_lake_gold`: **131,0 GiB**.

| Pasta | GiB | O que é |
|---|---:|---|
| `combinado/` | 105,5 | 30 materializações completas, uma por remessa (até 13/12) |
| `demografia/` | 14,1 | Gold do MVP e tabelas curadas |
| `contas/` | 5,3 | Contas públicas (8 releases do escopo `contas`) |
| `integrado/` | 4,7 | Tabela permanente da ADR-0062, desde 20/12 (6 commits no fato) |
| `sidra_nativo/` | 1,4 | `fact_onda_t*` nativas, por remessa |

Fora do volume, `data/local-releases/sinesp-*` guarda mais **13 GiB** de Gold de
releases do Sinesp (`integrado-r2` do `428d9652` e cópia do `1470b126`).

Fatos que definem a política (catálogo `odb-sinesp-p6-postgres` e logs Delta):

1. **Cada pasta `combinado/<remessa>` mistura duas coisas.** A base copiada
   (`indicator_observation`, `dim_*`, `bridge_*`), com 2 a 4,4 GiB, e as
   `fact_onda_t*` criadas naquela remessa, com cerca de 170 MiB no total, em
   `retomada004`, `009d`, `010b`, `011d`, `012d` e `013c`.
2. **Os releases recentes ainda usam as `fact_onda` dessas pastas.** O `96e03e50`
   (o último, servido na 3020) aponta para 2.049 tabelas em `combinado/` e 3.700 em
   `sidra_nativo/`. Apagar uma pasta inteira hoje quebraria todos os releases vigentes.
3. **A base de cada cópia só é usada por releases antigos:** um release por pasta,
   todos `validated` e nunca ativados. A exceção é a `retomada024d`, que serve o
   `0c475f08`, o release da beta e da pilha local 3010. O `428d9652` usa dela só
   `dim_geography` e `dim_geometry`.
4. **`integrado/` é autocontida:** caminhos relativos no log, nenhum hardlink. Ela
   nasceu do `428d9652` (`_consolidacao.json`).
5. **A inserção é só por acréscimo** (ADR-0062, item 3). O `96e03e50` contém todo o
   conteúdo do `0c475f08` mais os lotes 1 a 5. Em dados, ele já é o "release com
   tudo"; só está espalhado por cinco raízes.
6. **`demografia/indicator_observation`** (8,7 GiB) só é usada pelos releases do
   MVP de novembro. Entre eles está o `f1b77232`, ainda `active` no escopo
   `demografia`, que nenhuma pilha atual serve.
7. **Há quatro catálogos PostgreSQL** com registros de release. O
   `odb-sinesp-p6-postgres` é o catálogo vivo da Fábrica e contém o
   `opendatabrasil-postgres-1` e o `odb-combinado-postgres-1` como subconjunto.

## 2. Decisão proposta

### 2.1. Ponto de chegada: uma raiz, três papéis

Toda a Gold SIDRA e Sinesp fica em `integrado/`. Cada release passa a ser um conjunto
de versões Delta dessa raiz, e não mais um conjunto de pastas.

| Papel | O que é | Onde fica |
|---|---|---|
| **Vitrine** | o release servido na beta (e, depois, na produção) | uma versão validada de `integrado/` |
| **Desenvolvimento** | o release da pilha local, igual à beta ou à próxima candidata | uma versão validada de `integrado/` |
| **Inserção** | o trabalho da inserção SIDRA ainda não validado | a versão mais nova de `integrado/` (cada lote é um commit, sem cópia) |
| **Contas vigente** | `6142aa40`, escopo próprio | `contas/` (fora da consolidação) |
| **Retorno** | o release anterior da Vitrine, durante a janela de retorno | uma versão anterior de `integrado/` |

Como os papéis são versões da mesma tabela, mantê-los custa só os arquivos que
cada versão acrescentou. Não há cópia da base.

Todo release sem papel se **aposenta**. O registro, o manifesto, as provas de
qualidade e os eventos ficam no PostgreSQL para sempre. Só os bytes saem.

### 2.2. Segunda consolidação (C2)

Para chegar à raiz única, uma execução única, como a D-I1 de 20/12:

1. Parte do release da Inserção que estiver validado (hoje o `96e03e50`).
2. Copia para `integrado/` as tabelas citadas por ele que ainda estão fora dela:
   `fact_onda` de `combinado/` (0,2 GiB) e de `sidra_nativo/` (1,4 GiB), e as de
   `demografia/` (≈5,4 GiB). São cerca de 7 GiB, a única cópia desta ADR.
3. Registra um release novo, com o mesmo conteúdo e URIs só em `integrado/`.
4. Prova a igualdade: `EXCEPT ALL` nos dois sentidos por tabela, contagens, pares
   D-3, confronto integral (D-I2) e as 358 respostas da API idênticas.
5. Esse release vira **Desenvolvimento**. Ele vai à Vitrine pelo caminho normal
   (pacote, confronto e ativação). Então o `0c475f08` passa a **Retorno**.

As tabelas de `contas/` ficam fora da C2: é outro escopo, com release próprio.

### 2.3. O que é preciso para subir uma nova versão

O "kit mínimo" que a limpeza nunca pode tocar:

1. `integrado/` inteira: as versões dos papéis, o `_delta_log` completo e o
   `_consolidacao.json`.
2. Até a C2: as tabelas fora de `integrado/` citadas pelos releases com papel, nas
   versões fixadas.
3. O pacote do catálogo do release da Inserção, entrada obrigatória do acréscimo
   da ADR-0063 (hoje em `data/logs/orquestrador-o3-20261220/insercao-l005/e7/catalogo`
   e `base-96a58c1e/config`). Ele deve migrar para `data/local-releases/<release>/`,
   porque `data/logs` não é lugar de artefato vivo.
4. O dump do catálogo vivo, a imagem e o commit do código de cada release com papel.
5. Para a Vitrine: o pacote vigente e o do retorno no servidor. Localmente basta o
   manifesto com hashes, para que o próximo pacote saia por diferença.

### 2.4. Disponibilidade física separada da qualidade

O `status` (`draft`, `validated`, `active`, `superseded`, `failed`) **não muda** para
justificar remoção. A migração 0007 cria duas tabelas:

- `publication.release_storage`, uma linha por release: `disponibilidade` (`disponivel`,
  `arquivado`, `retirado`), `motivo`, `decidido_por`, `decidido_em` e `arquivos_removidos`
  (contagem, bytes e hash do inventário removido, que fica em `docs-local/retencao/`).
  Release sem linha está disponível.
- `publication.release_role`, uma linha por papel: `(release_id, papel)` com `papel` em
  `vitrine`, `desenvolvimento`, `insercao`, `retorno`, `contas_vigente` e `protegido`. Um release
  pode ter vários papéis; hoje o `0c475f08` é Vitrine e Desenvolvimento. **Aposentado é o release
  sem nenhum papel.**

Os papéis `vitrine`, `desenvolvimento` e `insercao` têm no máximo um release cada (índice único
parcial). Gatilhos no banco garantem a invariante entre as tabelas: um release com papel não pode
ser `retirado`, e um release `retirado` não recebe papel.
O resolvedor de releases da API recusa um release `retirado` com erro explícito,
em vez de falhar num arquivo ausente.

### 2.5. Unidade de limpeza: o arquivo referenciado, nunca a pasta

O coletor calcula o **conjunto vivo**:

- para cada `(storage_uri, delta_version)` de todo release com papel, em **todos** os
  catálogos inventariados, lê o log Delta naquela versão e reúne os arquivos `add`
  ativos, além do `_delta_log` da tabela inteira;
- normaliza os prefixos de montagem conhecidos (`/lakehouse/gold`, `/c6`, `/c8`,
  `/work/...`). **Uma URI que não pode ser resolvida bloqueia** qualquer remoção sob
  o prefixo que ela possa representar (são as 73.282 URIs `/work` da auditoria).

Fica **elegível** só o arquivo fora do conjunto vivo **e** de tabela citada apenas
por releases aposentados. Diretórios inteiros só saem quando nenhum arquivo deles é
vivo. Proibido: `VACUUM` e `cleanup_expired_logs` (ADR-0062, item 7), deduplicar
Parquet por hash, criar hardlinks, reescrever logs ou mover tabelas vivas.

### 2.6. Execução segura

O relatório e a aplicação protegem também o release `active` de cada escopo do catálogo
vivo e os releases indicados pelos argumentos `--servido` gerados por
`infrastructure/scripts/releases_servidos.sh`.

1. **Relatório por padrão.** `odb gold retencao relatorio` grava o inventário
   elegível (caminho, bytes, SHA-256, tabela, releases que citavam) e não apaga
   nada.
2. **Execução só com lista aprovada.** `odb gold retencao aplicar --lista <arquivo>
   --aprovado-por <nome>`. Antes de cada lote, o comando refaz o conjunto vivo,
   confere tamanho e mtime, e cancela se algo divergir do relatório aprovado.
   O lote é a pasta que contém as tabelas (`combinado/<release>/`, `sidra_nativo/`,
   `demografia/`...): no R0 são 29 lotes para 6.313 tabelas, e o inventário leva ≈40 s.
   Sem `--executar` é ensaio; `--max-lotes` (padrão 1) deixa a bateria rodar entre lotes.
3. **Antes e depois de cada lote:** a API de cada papel responde à bateria de 358
   consultas do D10.4 sem diferença, e o DuckDB lê as versões fixadas.
4. **Registro** em `publication.release_storage` e `release_event` na mesma
   transação da marcação `retirado`.
5. Sem remoção durante uma escrita Delta: o coletor usa a trava do orquestrador.
6. Apagar no volume do Docker Desktop **não devolve espaço ao Windows**. A
   compactação do disco virtual é uma etapa à parte, offline e com backup.

### 2.7. Retenção contínua

- A cada troca de papel (ativação na beta, nova candidata, lote validado), o coletor
  roda em modo relatório e propõe aposentar quem perdeu o papel.
- Em `integrado/`, os arquivos removidos por `OPTIMIZE`/`z_order` (Emenda 1) e por
  revisões oficiais saem quando nenhuma versão com papel os usa. É o único "vacuum"
  permitido, calculado pelos manifestos e não por idade.
- Nenhuma execução nova grava cópia da base fora de `integrado/`.

## 3. Ondas

| Onda | O que sai | GiB | Condição |
|---|---|---:|---|
| R0 | nada: migração 0007 (`release_storage` e `release_role`), papéis, coletor e relatório | 0 | aprovação desta ADR |
| R1 | base (`indicator_observation`, `dim_*`, `bridge_*`) das 29 pastas de `combinado/`, exceto a `retomada024d` | **≈101** | relatório sem URI bloqueante; 0 diferença na bateria |
| R2 | `demografia/indicator_observation` e dimensões do MVP | ≈9 | `f1b77232` passa a `superseded` (D4) |
| C2 | nada sai; a segunda consolidação grava ≈7 GiB em `integrado/` | −7 | lote da Inserção validado |
| R3 | `combinado/` e `sidra_nativo/` inteiros, tabelas de `demografia/` absorvidas, `data/local-releases/sinesp-*/gold` | ≈23 | release da C2 ativo na beta e janela de retorno vencida |

A R1 não depende da C2: nenhum release com papel usa esses arquivos. Ao fim da R3,
a Gold fica em cerca de 17 GiB no volume (≈12 de `integrado/` e ≈5 de `contas/`),
ante 131 GiB hoje, mais os 13 GiB liberados fora dele.

## 4. Decisões para o mantenedor

- **D1. Papéis hoje:** Vitrine `0c475f08`; Desenvolvimento `0c475f08` (a pilha 3010
  usa os mesmos dados com código novo); Inserção `96e03e50`; Contas `6142aa40`.
  Algum release a mais deve ficar protegido por auditoria, como o `a8d3bb0a` ou o
  `428d9652`?
- **D2. Apagar ou arquivar:** proposta é **apagar**, sem arquivo frio. Pelo acréscimo,
  o conteúdo dos releases aposentados está contido na `integrado/` (provas O1 e O2);
  manifesto, hashes e código ficam. Alternativa: arquivar no E: só o `0c475f08`
  antes da R3.
- **D3. Janela de retorno:** 14 dias e um confronto limpo. Antes de apagar o retorno
  local, confirmar que o servidor guarda o pacote anterior.
- **D4.** Passar o `f1b77232` (MVP, `demografia`) a `superseded`.
- **D5. Catálogos parados:** congelar `opendatabrasil-postgres-1` e
  `odb-combinado-postgres-1` com dump e desligá-los.
- **D6. Contas:** aposentar os 7 releases de `contas` além do `6142aa40`, incluindo o
  `e8bb048c`, que nunca foi ativado.

## 5. Consequências

- Os releases aposentados continuam auditáveis (manifesto, provas e linhagem), mas
  deixam de ser consultáveis sem regenerar. Isso cumpre o §17.3: o time travel não
  garante retenção indefinida.
- A retenção passa a ser uma pergunta sobre versões de uma raiz só, e não sobre 140
  releases espalhados.
- A C2 cria URIs novas para o mesmo conteúdo, e por isso um release novo, que passa
  pelo caminho completo até a beta (pacote, confronto e ativação).
- A limpeza passa a ser uma operação registrada e repetível, sem `rm` manual.

## 6. Implementação (após o aceite, playbook `claude-planner`)

| Unidade | Tipo | Dono |
|---|---|---|
| U1 Migração 0007 (`release_storage` e `release_role`) e recusa do release `retirado` no resolvedor | código | Codex |
| U2 Coletor `odb gold retencao relatorio` (conjunto vivo, normalização de URIs, bloqueios) | código | Codex |
| U3 `odb gold retencao aplicar` com reconferência, trava e registro | código | Codex |
| U4 Testes de contrato: versões com papel legíveis depois da coleta; URI não resolvida bloqueia | código | Codex |
| U5 C2: extensão do consolidador e provas | código | Codex |
| U6 Revisão, relatório R1, aplicação e runbook `docs/runbooks/retencao-gold.md` | outro | Claude |
