# Modelo do Power BI para o Sinesp (ADR-0067)

O protótipo gera um `.pbit` sem dados nem credenciais. O modelo solicita ao Power BI Desktop o
Parquet de homicídio doloso por município e sexo na abertura. A página
**Visão geral** fica em branco para você montar os visuais.

## Gerar na raiz do repositório

```bash
uv run python infrastructure/scripts/powerbi/gerar_pbit.py --saida /tmp/odb-pbit/sinesp.pbit
uv run python infrastructure/scripts/powerbi/gerar_pbit.py --recorte populacao --saida /tmp/odb-pbit/populacao.pbit
```

Recortes de exemplo (`RECORTES`):
- `sinesp`: homicídio doloso por município × mês × sexo (fluxo: as medidas somam meses);
- `populacao`: população por município × sexo × idade, Censos 2010 e 2022 (estoque: as medidas
  usam o último ano do contexto e nunca somam anos). "Idade" é ordenada pela coluna calculada
  oculta "Idade inicial", calculada na consulta Power Query (uma coluna DAX daria dependência circular). Medidas com formato: População, Crescimento desde 2010, Mulheres (%) e
  60 anos ou mais (%).

O script usa só a biblioteca padrão e cria a pasta de destino se necessário.
Para outro recorte, forneça a `gerar_pbit(recorte)` uma descrição como `SINESP`,
com as colunas na ordem do Parquet, a visibilidade e as medidas próprias do KPI.

## Abrir e conferir

1. Abra o `.pbit` no Desktop. Confirme **Servidor** como `http://127.0.0.1:8010`
   se a API externa estiver acessível nesse endereço. Para outro servidor, use a
   origem HTTPS de confiança, sem caminho nem chave.
2. Na primeira conexão, escolha **Básica** para a origem. Preencha o usuário com
   qualquer nome (a API o ignora) e use sua chave de API como senha. A chave deve
   permitir o recorte municipal completo. Se a credencial já estiver salva, o
   Desktop pode reutilizá-la. Confira se **Atualizar** funciona sem pedi-la de novo.
3. Confira as 22 colunas de **Dados** na exibição de modelo (oito ocultas) e a
   relação ativa de `Dados[periodo_inicio]` para `Calendario[Date]` (muitos para um).
   Crie uma tabela com **Ano-mês** e as três medidas. Para um município e um mês,
   compare **Total oficial** com a linha de Total e **Soma das categorias** com as
   demais linhas. As duas medidas podem divergir. **Municípios com registro**
   conta cada município com Total positivo só uma vez no intervalo.

## Como as consultas chegam ao Desktop

O Desktop 2.161.851.0 (x64, pt-BR) recusou o protótipo anterior com
`MashupValidationError`. O diagnóstico mostrava apenas `section Section1;`.
O [Pulse da Microsoft](https://github.com/microsoft/coe-starter-kit/blob/main/CenterofExcellenceResources/Release/Collateral/CoEStarterKit/Pulse_CoEDashboard.pbit)
(SHA-256 `4684870a190b3a1ce8873143fb9b05f2b4240ef1e81e31387629079f2698b9a0`)
**não tem `DataMashup` nem `Connections`**. A ausência da primeira parte, por si só,
não explica a falha. O Pulse usa versão 1.30, compatibilidade 1550 e `powerBI_V3`,
como o protótipo. Ele inclui `UnappliedChanges`, tema, configurações de consulta
e `SecurityBindings`.

Segunda tentativa (30/12): com `DataMashup` e `UnappliedChanges` juntas, o Desktop
recusou com "UnappliedChanges and DataMashup are mutually exclusive but both are present
in the package". O `.pbit` passou a levar só `UnappliedChanges`, como o Pulse. A
`DataMashup` continua disponível em `gerar_data_mashup()` para pacotes sem
`UnappliedChanges`, mas não entra no `.pbit`.

O gerador escreve as mesmas duas consultas no `DataModelSchema` e em `UnappliedChanges`.

- `DataModelSchema` contém a expressão M de **Servidor** com `meta` de parâmetro
  obrigatório e a partição de importação de **Dados** com `source.type = "m"`.
  Ambas têm `PBI_ResultType` e `PBI_NavigationStepName`. A ordem está em
  `PBI_QueryOrder`. O calendário continua em DAX.
- `UnappliedChanges` repete os textos e os identificadores `lineageTag` do modelo,
  como no Pulse. Apenas **Dados** carrega como tabela. A consulta usa
  `Parquet.Document(Binary.Buffer(Web.Contents(...)))` com `RelativePath` e
  somente `level` e `dimensions` no recorte do Sinesp.
- `gerar_data_mashup()` (fora do `.pbit`) produz as duas declarações `shared` em `Formulas/Section1.m`.
  O fluxo segue a [MS-QDEFF §2.2](https://learn.microsoft.com/en-us/openspecs/office_file_formats/ms-qdeff/22557f6d-7c29-4554-8fe4-7b7a54ac7a2b).
  A versão zero precede quatro campos com tamanhos em bytes (uint32 little-endian).

## Estrutura binária conferida

Como o Pulse não traz o fluxo, a comparação usa dois modelos 1.12 com
compatibilidade 1400. [Simple.pbit](https://github.com/pbi-tools/pbi-tools/blob/71681a4542216decc1a4d647fa6c4c56a447990c/tests/data/Simple.pbit)
fornece o exemplo de tabela e
[AzureBlobStorageAnalytics.pbit](https://github.com/taddison/blog-power-bi-azure-storage/blob/616410932c2c9276695ed1991a2755bf3ed6d562/AzureBlobStorageAnalytics.pbit)
também inclui um parâmetro de texto.

1. O ZIP interno contém, nessa ordem, `Config/Package.xml`, `[Content_Types].xml`
   e `Formulas/Section1.m`. O pacote usa as versões do Simple (2.56.5023.942,
   mínima 1.5.3296.0) com cultura pt-BR. Os XMLs têm declaração e BOM UTF-8.
   O M usa UTF-8 sem BOM, CRLF duplo entre declarações e LF dentro de `let`.
2. `PermissionList` mantém o firewall habilitado e a avaliação de versões futuras
   desabilitada.
3. Os [metadados](https://learn.microsoft.com/en-us/openspecs/office_file_formats/ms-qdeff/778afc2c-02b2-4d91-aa30-52a6067b8cb9)
   têm versão zero e dois campos com tamanho próprio, o XML
   `LocalPackageMetadataFile` e um ZIP vazio. `AllFormulas` registra zero
   relações entre consultas M em `Relationships` (convenção de
   [coleção vazia](https://github.com/ONLYOFFICE/DocumentServer/issues/3697)).
   Há um item `Formula` para cada consulta. `Servidor` usa `sConnectionOnly`.
   Apenas `Dados` tem `FillToDataModelEnabled=l1`. Pela
   [seção 2.5.1](https://learn.microsoft.com/en-us/openspecs/office_file_formats/ms-qdeff/aef664f7-e00b-4683-9724-0dec509dc658),
   `FillEnabled` controla a carga em planilha e fica em `l0`. O modelo não
   simula um histórico de atualização.
4. Os vínculos internos de permissão ocupam 218 e 294 bytes nos exemplos antigos.
   A [seção 2.6](https://learn.microsoft.com/en-us/openspecs/office_file_formats/ms-qdeff/d0959ba8-ac8d-4bee-bb58-9a869d7b226a)
   permite um único byte nulo, usado aqui. Comprimento zero é inválido.

Para inspecionar um modelo com essa parte, use
`decodificar_data_mashup(pacote.read("DataMashup"))` com um `ZipFile` aberto.
A função confere versões e comprimentos e devolve os campos em bytes. Os testes
abrem os ZIPs e conferem as fórmulas, o XML e a ausência de credenciais.

```bash
uv run pytest -q tests/unit/powerbi
```

Os testes opcionais procuram os três arquivos pelos nomes originais em
`/tmp/odb-pbit-ref/`. Sem os arquivos, o pytest pula os respectivos casos.
Para o Pulse atual, a conferência compara `UnappliedChanges` com o modelo.
Os outros dois passam pelo mesmo decodificador do protótipo. O gerador
não lê as referências nem depende de rede.

## O que falta confirmar no Desktop

A [abertura do modelo](https://learn.microsoft.com/pt-br/power-bi/create-reports/desktop-templates)
ainda precisa de teste no Windows. Falta saber se o Desktop aceita o pacote só com
`UnappliedChanges` e o `DataModelSchema` e se reconhece **Servidor**.

O tema `CY21SU11` é mínimo. O gerador omite `SecurityBindings` externo e a
respectiva entrada no manifesto. Não há equivalente portátil confirmado para
o conteúdo binário do Pulse. A regra do byte nulo vale apenas dentro da
`DataMashup`. O teste no Desktop também deve conferir o tema, o carregamento
do Parquet, tipos, calendário, relação, medidas e atualização.

Se houver falha, registre a versão do Desktop, a etapa e a mensagem sem credenciais.
