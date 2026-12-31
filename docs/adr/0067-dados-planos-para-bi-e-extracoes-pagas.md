# ADR-0067: Dados planos para BI por endereço e extrações pagas

- **Data:** 30/12/2026.
- **Estado:** aceita pelo mantenedor em 30/12/2026 ("tome todas as decisões necessárias e
  implemente tudo"). Etapa 1 (rota de dados planos e piloto Sinesp) implementada localmente;
  etapa 1b (conferência da soma dos municípios) aprovada em 30/12 e implementada localmente,
  sem commit; formato Power BI com `.pbit` genérico como caminho principal aprovado e
  implementado localmente em 30/12 (itens 21–24), sem commit;
  etapa 2 (extrações pagas) só desenhada.
- **Relacionadas:** ADR-0043 (exportação rastreável), ADR-0065 (pacote BI), ADR-0066 (API
  externa, chaves e quotas), ADR-0027 (contagem de downloads), §11.4 e §18.5 do prompt mestre.

## Contexto

O kit do Power BI (`opendatabrasil-power-query.pq`) lia `/kpis/{id}/table`, que devolve a
tabela no formato de exibição do portal (uma coluna por período e categoria, rótulos como
"2022 › Homens"). Para virar dados, o código M precisava paginar, desmontar células e deduzir
o Total pela profundidade. O resultado era difícil de editar e, pior, gravava a chave no `.pbix`
(o próprio arquivo avisava), o que contraria a regra de não vazar o token.

As APIs de dados abertos mais usadas em BI (SGS do Banco Central, Eurostat, OCDE, Banco
Mundial) entregam um endereço que devolve CSV plano: no Power BI basta "Obter dados → Web".

Também foram avaliados, e adiados:
- **Motor SQL aberto ao cliente** (Trino em um nó, ou PostgreSQL com pg_duckdb, com
  conectores ODBC, JDBC e ADBC): exigiria exceção à §11.4, carga a cada atualização de cada
  cliente e, no caso do PostgreSQL, porta TCP que o túnel da borda não carrega. Apache Polaris,
  MinIO, Ranger e OPA não se justificam com uma máquina e uma Gold em Delta.
- **Feed OData**: é o que mais se parece com "conectar como no Databricks" (o navegador do
  Power BI lista as tabelas e pagina sozinho), mas o FastAPI não tem biblioteca madura para isso.
  Fica como evolução, se os usuários pedirem.

## Decisão

### Etapa 1: rota de dados planos (implementada)

1. **Rota nova, só na API externa** (exige chave, quotas e registro de uso da ADR-0066):

   ```
   GET /api/v1/kpis/{kpi_id}/dados.csv
   GET /api/v1/kpis/{kpi_id}/dados.parquet
   ```

   Parâmetros, os mesmos do portal: `level` (obrigatório, **um só**), `within`, `periods`,
   `dimensions`, `categories`, `grain`, `correction`. Sem `periods`, vêm **todos** os períodos
   (é o que se espera de um arquivo para BI), ao contrário das rotas de tela, que usam o mais
   recente.

2. **Conteúdo:** as mesmas linhas, colunas e regras da exportação plana (ADR-0043): formato
   longo, uma linha por observação, uma coluna por classificação pedida (com `_code` e
   `_category_key`), `valor`, `status`, `unidade`, `value_exact`, `source_table_id`,
   `kpi_id`, `indicator_id` e `release_id`. Valor ausente fica vazio, nunca zero.
   - Só nesta rota, mais duas famílias de colunas para o BI: `<classificação>_e_total`
     (verdadeiro na linha do Total, que vem junto das categorias; filtrar falso evita somar o
     Total duas vezes) e `periodo_inicio`, `periodo_fim`, `periodo_rotulo` e `ano`, pelas
     regras do calendário do pacote BI (ADR-0013, ADR-0065), para o eixo de datas. Tirando essas
     colunas, o CSV é idêntico ao `dados.csv` do `POST /exports` do mesmo pedido (teste).
   - CSV puro (não ZIP), UTF-8 com BOM, ponto decimal: abre direto no Power BI, no Excel e em
     qualquer linguagem.
   - Parquet com os metadados da ADR-0043 na chave `odb_metadata` do arquivo.
   - Cabeçalhos `X-ODB-Release`, `X-ODB-Rows`, `X-ODB-KPI`, `X-ODB-Format` e
     `Content-Disposition`.

3. **Um recorte por endereço.** Níveis diferentes ou dimensões exclusivas que não se cruzam
   naquele nível (ADR-0016) recusam com 422 e a explicação. Misturar recortes num arquivo só faz
   o BI somar o mesmo total duas vezes. Para dois detalhamentos (por exemplo sexo e idade), o
   usuário usa dois endereços, que compartilham as colunas de território e período.

4. **Autenticação:** a chave pessoal vale como `Authorization: Bearer <chave>` ou como
   autenticação **Básica** (senha = chave; o usuário é livre e é ignorado). A Básica é a
   credencial nativa do conector Web do Power BI e do Excel: a chave fica guardada pelo programa,
   fora do `.pbix`, e nenhuma linha de código M é necessária. A chave no endereço continua
   recusada com 400. O 401 anuncia `Bearer` e `Basic realm="OpenDataBrasil"`.

5. **Teto por arquivo vem do plano.** Campo opcional `linhas_por_arquivo` em
   `configs/api_externa/planos.toml`; sem ele, vale `export_max_rows` (10.000, como no portal).
   O arquivo nunca sai truncado: acima do teto, 413 com a explicação. O plano novo `bi_piloto`
   (5 milhões de linhas por arquivo, 50 milhões por dia) serve ao piloto com o Sinesp; o plano
   `piloto` não muda.

6. **Proteção do servidor:** a rota é consulta cara (semáforo global de consultas caras da
   ADR-0066) e fica fora do teto de 5 MB das páginas JSON, como as exportações. Recortes
   municipais sem `within` são lidos em lotes por UF, para limitar a memória; o arquivo final é o
   mesmo. Como o Power BI atualiza várias consultas ao mesmo tempo, o pedido de dados planos
   espera até 60 s pela vaga do semáforo antes do 503 (as outras consultas caras seguem com 1 s).

7. **Kit `.pq` removido.** A documentação (`/api/documentacao`) passa a ensinar: copiar o
   endereço, "Obter dados → Web" (ou "Parquet"), credencial Básica com a chave como senha.

### Etapa 2: extrações pagas (desenhada, não implementada)

8. **Pedido, recorte e arquivo.**
   - *Pedido*: o que o usuário pediu, para cobrança, histórico e repetição (id por usuário).
   - *Recorte*: uma consulta canônica (parâmetros ordenados, "todos os municípios" em vez da
     lista completa, período concreto em vez de "mais recente", release fixado), identificada
     pelo SHA-256 da forma canônica. Pedidos iguais de usuários diferentes caem no mesmo recorte.
   - *Arquivo*: o Parquet ou CSV do recorte, sem dono.
   O endereço da etapa 1 já é a forma serializada do recorte: a etapa 2 acrescenta o cache e o
   registro sem mudar o endereço que o cliente usa.

9. **Sem teto de linhas para o pago.** O controle passa a ser: gerações simultâneas (uma ou duas,
   num worker separado da API, com memória própria), geração única por recorte (pedidos iguais
   esperam o mesmo arquivo) e volume baixado por mês, que também é a base da cobrança.

10. **Retenção de 1 hora após o último download.** Depois disso o arquivo é apagado e fica o
    registro do recorte (consulta canônica, release, linhas, SHA-256). Um novo pedido regera o
    arquivo e confere o SHA-256 (exige ordenação e configuração fixas do DuckDB, a validar).
    O limite de 1 GB de um modelo do Power BI Pro é do usuário: ele recorta o pedido.

11. **Tempo de geração e a borda.** O túnel da Cloudflare corta a resposta que não começa em
    100 s (erro 524). Recortes que passarem de cerca de 60 s são gerados com antecedência, na
    ativação de cada release, e não seguem a regra de 1 hora. Na VPS, sem o túnel, o limite deixa
    de existir.

12. **Autenticação em duas camadas.**
    - Portal (cadastro, plano e pedidos): Keycloak com OAuth e MFA obrigatório para conta paga.
    - Ferramentas (Power BI, Excel, Python, R): a chave de dados da etapa 1, só leitura, só para
      os pedidos do dono, com validade e revogação imediata. Criar ou trocar a chave exige login
      recente com MFA (`acr=otp`, como na administração).
    - Scripts automatizados (opcional): conta de serviço do Keycloak por cliente, com token de
      5 minutos.

13. **Contra vazamento do token:**
    - só no cabeçalho, nunca no endereço; só HTTPS com HSTS;
    - o Caddy remove `Authorization` e `Cookie` dos registros, configurado explicitamente; a API
      nunca registra cabeçalhos nem repete o token em mensagens de erro (teste automatizado);
    - o banco guarda só o hash do segredo, com uma chave secreta extra (pepper) fora do banco;
    - formato com prefixo e dígito verificador, para reconhecer vazamentos em repositórios
      públicos;
    - uso anômalo (muitas redes, pico de volume) suspende a chave e avisa o dono;
    - a Cloudflare abre o TLS na borda e vê os cabeçalhos: na VPS, o domínio dos dados deve
      sair do proxy da Cloudflare (decisão do mantenedor antes da etapa 2);
    - para conta paga, o registro de downloads guarda a rede de origem por segurança; a política
      de privacidade precisa dizer isso antes da etapa 2.

14. **Antes de abrir a etapa 2:** revisar as licenças das fontes para uso comercial, decidir se as
    contas públicas com pessoas físicas entram no plano pago, atualizar os termos de uso e a
    política de privacidade, e aprovar o gateway de pagamento (§28.5).

### Etapa 1b: conferência da soma dos municípios (aprovada e implementada em 30/12)

A medição de 30/12 (Andamento) mostrou que somar os municípios reproduz o valor oficial em alguns
indicadores, mas não em todos. Na população por sexo e idade, a soma bateu em 100% das linhas de
UF, região e Brasil. No homicídio doloso do Sinesp, o Total oficial ficou 0,16% acima da soma no
Brasil, por causa de vítimas que a fonte atribui à UF sem município. O recorte por sexo, além
disso, só existe no município. Por isso, hoje a consulta pronta entrega um endereço por nível.

Decisões do mantenedor ao aprovar (30/12), que refinam os itens 15 a 17:

- **Fluxo e estoque sem atributo novo:** só a agregação temporal `sum` soma períodos; qualquer
  outra usa o último período do contexto.
- **Resultado só no arquivo do release:** `bi.json.gz` (esquema `odb-bi/1`) e o seu `.sha256`,
  ao lado do índice de metadados do catálogo. O manifesto, a tabela de publicação, o registro e a
  reprodução não mudam.
- **Regra conservadora:** a linha oficial entra na comparação só com estado `valid`, `true_zero`
  ou `rounded_zero` e com valor; um grupo em que algum município não tem valor fica fora e conta
  como incompleto; `derived_sum` e `partial_sum` nunca são tratados como oficiais; sem nenhuma
  comparação válida, o indicador fica sem classe.

15. **Conferência no fechamento do release, na Fábrica.** Para cada indicador publicado com nível
    municipal, um passo Polars soma os municípios por UF, região e Brasil, para cada período e
    recorte, e compara a soma com a linha oficial do mesmo nível. Só entram linhas oficiais com
    valor (válido ou zero verdadeiro). A Vitrine não calcula nada (§26.2).

16. **O resultado vira metadado do release**, guardado no manifesto e no catálogo como estatística
    resumida (§12.5): linhas comparadas, linhas iguais, diferença líquida e absoluta, e linhas
    oficiais indisponíveis em que o município tem valor. Com isso, cada indicador recebe uma
    classe:
    - `soma_confere`: todas as linhas comparadas são iguais;
    - `soma_diverge`: há diferença em alguma linha ou nível;
    - `nao_somavel`: medida não aditiva pelo descritor (taxa, percentual, média, mediana), sem
      conferência;
    - `sem_municipio`: o indicador não chega ao município.

17. **A classe decide o que a exportação oferece:**
    - `soma_confere`: a consulta pronta e o `.pbit` entregam só o arquivo municipal, e o modelo
      monta a hierarquia região → UF → município;
    - `soma_diverge`: o arquivo municipal vem junto com o oficial de UF e de Brasil, com uma
      medida "Diferença para o oficial" e uma nota que explica a origem da diferença;
    - `nao_somavel` e `sem_municipio`: um endereço por nível, como hoje.

    A escolha pode ser trocada pelo usuário; a classe só define a sugestão.

18. **Coluna de região no arquivo municipal.** A linha municipal já traz `uf`; passa a trazer
    também `regiao` (o nome da grande região). É uma coluna nova, compatível com o contrato
    atual, e nenhuma coluna muda.

19. **Região calculada não é valor oficial.** O Sinesp não publica região: a Gold a calcula
    somando UFs (`derived_sum`, ou `partial_sum` quando falta alguma UF). A exportação e o `.pbit`
    mostram esse estado e nunca o apresentam como valor da fonte.

20. **Custo e riscos, a medir antes de aprovar:**
    - o tempo da conferência por release depende de quantos indicadores municipais há. Só se
      mediram dois. Pela API, o arquivo municipal do Sinesp leva cerca de 50 s; lido direto da
      Gold pelo Polars, deve levar menos, a medir;
    - a classe vale por release: um release novo pode fazer um indicador passar de
      `soma_confere` a `soma_diverge`, e a consulta pronta muda junto;
    - a explicação da diferença (vítimas sem município, revisões, sigilo) depende da fonte. A
      conferência mostra quanto difere, não por quê.

### Formato Power BI: `.pbit` principal, consulta como alternativa (aprovado em 30/12)

21. **O pedido de Power BI entrega os dois.** O mantenedor decidiu em 30/12 ("os dois, com o
    .pbit como principal").
    - **Principal:** o botão baixa um modelo `.pbit` sem dados e sem chave. O usuário abre o
      arquivo, confirma o parâmetro Servidor e informa a chave como credencial Básica. O modelo
      já traz a tabela, o calendário, a relação, as medidas básicas e a ordenação das
      categorias. Com a etapa 1b, traz também a hierarquia, ou o oficial de UF e Brasil ao lado.
    - **Alternativa, na mesma janela:** a consulta M de hoje, para quem acrescenta a tabela a um
      modelo que já tem. Serve também de saída de emergência se o `.pbit` falhar numa versão do
      Power BI.

22. **Gerador genérico, sem receita por indicador.** O modelo sai do catálogo do release:
    - as colunas, do contrato do arquivo da rota;
    - o calendário, do grão;
    - as medidas básicas (Total oficial, Soma das categorias e Municípios com registro), da
      aditividade e do tipo do indicador: fluxo ou estoque (no estoque, vale o último período
      do contexto);
    - a ordem das categorias, do descritor, por coluna calculada na consulta Power Query (a
      coluna DAX equivalente dá dependência circular).

    Medidas analíticas próprias, como "Crescimento desde 2010", ficam fora do gerador genérico.
    Os dois recortes de `infrastructure/scripts/powerbi/gerar_pbit.py` passam a ser exemplos e
    testes de regressão.

23. **Onde é gerado.**
    - Endereço proposto: `GET /api/v1/kpis/{kpi_id}/modelo.pbit`, com os mesmos parâmetros do
      arquivo de dados. O código do gerador sai do script e vai para um pacote.
    - O arquivo tem cerca de 6 KB e não lê a Gold. Por isso não usa a fila de consultas caras
      nem cobra linhas: só o limite de pedidos por minuto. Sem dados e sem chave, pode ser
      baixado sem login.
    - O parâmetro Servidor vem preenchido com a base da API externa
      (`NEXT_PUBLIC_API_EXTERNA_URL` no portal, a mesma base na API).

24. **Risco aceito: a Microsoft não documenta o formato `.pbit`.**
    - Os testes automáticos conferem a estrutura do pacote.
    - A cada versão nova do Power BI Desktop, abrir à mão um dos modelos de exemplo antes de
      publicar.
    - Se o modelo deixar de abrir, o botão principal volta a ser a consulta, sem mudar a rota de
      dados.

## Consequências e limites

- O uso aberto e o pago usam o mesmo endereço; não há dois produtos para manter.
- Sem DirectQuery. Como o dado só muda quando sai um release, isso quase não custa nada.
- A §11.4 continua valendo: o cliente escolhe parâmetros de uma lista, nunca envia SQL.
- O arquivo gerado é cache descartável (§10.8), nunca uma segunda Gold.
- O tempo e a memória do maior recorte medidos no piloto estão no Andamento; eles decidem se a
  etapa 2 precisa de pré-geração.

## Andamento

- 30/12/2026: etapa 1 implementada e testada localmente, sem commit:
  - rota `GET /api/v1/kpis/{kpi_id}/dados.{csv,parquet}` só na API externa; Bearer e Básica;
    `linhas_por_arquivo` por plano e plano `bi_piloto`; lotes por UF no nível municipal;
    teto do motor para exportações configurável (`ODB_DUCKDB_EXPORT_MAX_ROWS`, padrão 200 mil);
    colunas `_e_total` e de período; kit `.pq` removido e `/api/documentacao` reescrita;
  - `POST /exports` byte a byte igual antes e depois (10 pedidos comparados por SHA-256);
  - corrigido no caminho: o `.dockerignore` não liberava a `POLITICA-DE-PRIVACIDADE.md` e o build
    do portal falhava desde a página /privacidade; o Dockerfile da API deixou de copiar o `.pq`;
  - três pedidos simultâneos (dois municipais) terminaram todos com 200, em fila, em 1 s, 16 s e
    32 s;
  - piloto na pilha local (release `0c475f08`, que tem 6 KPIs do Sinesp; API externa em
    127.0.0.1:8010, um worker, 1 GB de memória do DuckDB e teto de 1 milhão por lote):

    | Recorte | Linhas | Parquet | Tempo |
    |---|---:|---:|---:|
    | homicídio doloso, município × mês × sexo | 3.137.736 | 12,1 MB | 40,9 s |
    | latrocínio, município × mês × sexo | 3.137.736 | 11,4 MB | 40,5 s |
    | feminicídio, município × mês | 784.434 | 3,1 MB | 14,8 s |
    | homicídio doloso, município × ano × sexo (`grain=ano`) | 267.048 | 1,2 MB | 18,2 s |
    | estupro, morte por intervenção e roubo de veículo, UF × mês | 3.795 a 15.228 | 0,1 a 0,2 MB | < 0,5 s |

    O CSV do maior recorte tem 690 MB e levou 45,9 s; o pico de memória do contêiner foi de
    3,8 GB (limite de 6 GB). Os recortes municipais completos cabem nos 100 s da borda, mas sem
    folga para dois ao mesmo tempo: o semáforo de consultas caras (1) é o que segura.
  - primeiro teste do mantenedor no Power BI Desktop: a credencial Básica passou, mas o
    conector Parquet recusou a resposta ("Não é possível usar o Parquet.Document com valores
    binários de streaming"). O conector lê o arquivo aos saltos, com pedidos `Range`. Correção:
    o Parquet pronto fica 1 h em disco (`ODB_API_EXTERNA_FLAT_CACHE_DIR`, chave SHA-256 de
    release, plano, caminho e parâmetros, prazo renovado a cada leitura) e é servido com
    `Accept-Ranges: bytes`. Os saltos sobre um arquivo pronto não entram na fila nem consomem a
    quota da chave, e as linhas só são cobradas na resposta 200. O gzip não age nessa rota. Na
    pilha local, o maior recorte foi gerado em 47,5 s e cada salto respondeu 206 em cerca de
    65 ms (40 seguidos, sem 429). Isso antecipa, só para o Parquet, o arquivo guardado por 1 h
    da etapa 2 (item 10);
  - mesmo com `Range`, cache privado e `HEAD`, o conector Parquet do Power BI Desktop seguiu
    recusando o endereço direto ("valores binários de streaming"): ele baixa o arquivo inteiro
    várias vezes e não lê por intervalos. O que funciona é a consulta M
    `Parquet.Document(Binary.Buffer(Web.Contents(base, [RelativePath, Query])))`, que guarda o
    arquivo na memória antes de abri-lo. Esse passa a ser o único caminho documentado:
    - a janela de exportação do painel ganhou o formato **Power BI**, que mostra a consulta pronta
      (uma por nível e grão), sem a chave, com os passos Consulta nula → Editor Avançado →
      credencial Básica; a base vem de `NEXT_PUBLIC_API_EXTERNA_URL` (padrão
      `https://api.opendatabrasil.org`);
    - `/api/documentacao` troca "Obter dados → Parquet" pelo mesmo modelo;
    - pedidos sobre um Parquet já pronto (inteiro, parcial ou `HEAD`) não consomem a quota da
      chave nem cobram linhas: o Power BI repete o download inteiro várias vezes por carga;
  - protótipo de modelo do Power BI (`.pbit`) gerado em Python, sem dados
    (`infrastructure/scripts/powerbi/gerar_pbit.py`): parâmetro Servidor, tabela Dados com a
    consulta acima, calendário, relação e três medidas (Total oficial, Soma das categorias,
    Municípios com registro). O formato do `.pbit` não é documentado pela Microsoft. Abriu e
    carregou no Power BI Desktop 2.161 (dezembro de 2026) na terceira tentativa: a 1ª faltava a
    parte de consultas (`MashupValidationError`); a 2ª levava `DataMashup` e `UnappliedChanges`
    juntas, que são mutuamente exclusivas; a 3ª, só com `UnappliedChanges` (como o modelo público
    da Microsoft), carregou. Um segundo exemplo (população por município × sexo × idade, Censos
    2010 e 2022, 735 mil linhas) também carregou, com medidas de estoque (último ano do contexto)
    e "Idade" ordenada por uma coluna calculada na consulta Power Query (a coluna DAX equivalente
    deu dependência circular);
  - medição da soma dos municípios contra o oficial, nos arquivos da rota, release `0c475f08`:

    | Indicador | Nível | Linhas comparadas | Iguais | Diferença líquida |
    |---|---|---:|---:|---:|
    | população por sexo e idade (735.240 linhas municipais) | UF / região / Brasil | 3.564 / 660 / 132 | 100% | 0 |
    | homicídio doloso por sexo (3.137.736 linhas municipais) | UF | 13.408 | 13.257 | −1.196 (−0,14%) |
    | homicídio doloso por sexo | Brasil | 151 | 91 | −791 (−0,16%) |

    No Sinesp, a soma dos municípios fica abaixo do oficial em 7 UFs; Roraima tem 1.094 das
    1.196 vítimas a menos, em 31 meses. No recorte por sexo, 1.772 linhas de UF e 413 de Brasil
    estão indisponíveis na fonte, mas 1.375 dessas linhas de UF têm 106 mil vítimas nos
    municípios. A região, calculada pela Gold a partir das UFs, fica 12% abaixo da soma dos
    municípios por causa dessas UFs sem recorte por sexo. Daí a proposta da etapa 1b;
  - falta: o teste do mantenedor no Power BI Desktop, no Excel e na atualização agendada do
    Serviço do Power BI (relatório do piloto no ops, `docs/relatorios/2026-12-30-piloto-dados-planos-bi.md`).
- 30/12/2026 (noite): etapa 1b e `.pbit` genérico implementados e testados localmente, sem
  commit:
  - conferência na Fábrica (`odb_orchestration.conferencia_municipios`, script
    `infrastructure/scripts/conferir_soma_municipios.py`) e arquivo do release
    (`odb_orchestration.catalogo_bi`, etapa `bi` do empacotamento entre `navegacao_familias` e
    `camadas`); a API lê o arquivo (`BiCatalog`) e nunca calcula;
  - a conferência lê a Gold em lotes de indicadores e blocos de até 4 milhões de linhas: o
    release `0c475f08` inteiro (35.415 indicadores) levou 80 s com pico de 3,2 GiB. A primeira
    versão, sem blocos, morreu por memória em 13 s com 14 GB;
  - classes no release `0c475f08`: 129 `soma_confere`, 25 `soma_diverge`, 785 `nao_somavel`,
    34.476 `sem_municipio`, nenhum sem classe. Entre os `soma_diverge`: homicídio doloso,
    feminicídio e latrocínio do Sinesp, PIB dos municípios, população estimada, óbitos,
    nascidos vivos, produção das lavouras e área territorial;
  - pela regra conservadora, a população confere em 19.008 de 19.008 linhas de UF e 2.376 de
    2.376 de região; o Brasil fica sem comparação (792 grupos incompletos, por municípios
    criados depois do Censo 2010). No homicídio doloso, 12.770 de 12.921 linhas de UF são iguais
    (diferença líquida −1.196) e 1.193 linhas oficiais indisponíveis têm valor municipal; região
    e Brasil ficam sem comparação, porque toda linha tem algum município sem valor. Os −0,16% do
    Brasil medidos antes, sobre a soma com faltas, ficam assim de fora da classe;
  - coluna `regiao` no arquivo municipal (sem nulos no Parquet da população, 735.240 linhas);
    a versão do contrato de colunas entrou na chave do cache de 1 h;
  - gerador em `odb_api.powerbi` e rota pública `GET /api/v1/kpis/{kpi_id}/modelo.pbit`, só na
    API externa, sem login, fora da fila de consultas caras e sem cobrança de linhas; o nome do
    arquivo leva KPI, nível e grão. `export-options` ganhou o bloco `powerbi` (classe, níveis
    sugeridos e se há modelo). O script `gerar_pbit.py` virou demonstração dos dois recortes;
  - com `soma_diverge`, o modelo traz as tabelas Dados (municipal), OficialUF e OficialBrasil e
    a medida "Diferença para o oficial"; com `soma_confere`, só Dados e a hierarquia
    região → UF → município. Os dois modelos têm 9 partes, sem `DataMashup` e sem chave
    (Sinesp 9.768 B, população 7.400 B; cerca de 1 s pela API);
  - portal: na janela de exportação, o `.pbit` é a ação principal quando há modelo e a consulta
    M fica como alternativa; `/api/documentacao` explica os dois;
  - compose da Vitrine: o catálogo do release entra nas duas APIs por `ODB_CATALOGO_DIR`
    (`/catalogo`, só leitura) e a API externa recebe `ODB_API_EXTERNA_URL`;
  - testes: 1.705 passaram e 92 pulados na suíte Python; portal com tsc, eslint e vitest
    (447/447);
  - ressalvas: o modelo municipal pode passar do teto de linhas do plano padrão (10 mil por
    arquivo) e o Power BI recebe 413; um erro 422 ou 503 do `.pbit` abre JSON no navegador; o
    envoltório `serve_combinado_beta.py` da beta monta as dependências da API à mão e precisa
    receber o `BiCatalog`, senão a rota responde 503; falta abrir os dois modelos no Power BI
    Desktop.
