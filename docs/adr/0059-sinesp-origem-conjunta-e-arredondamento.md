# ADR-0059 — Sinesp: origem canônica, cruzamentos e pesos com 13 casas

> Correção decidida pelo mantenedor em18/12/2026: a
> [ADR-0060](0060-somas-disponiveis-e-alertas-de-lacunas.md) substitui a propagação
> de lacunas em somas temporais e corrige a contribuição de linhas Sinesp com
> Total zero e sexo vazio. Os trechos abaixo conservam a decisão anterior onde
> houver divergência; aplicar a ADR-0060 nesse escopo.


Estado: aceito pelo mantenedor em 17/12/2026. Suporte implementado e histórico dos
12 snapshots locais validado em 18/12/2026; integração ao serviço pendente.

## Contexto

O catálogo inicial do Sinesp expõe seis eventos. A transformação original produz
totais e marginais, sem conservar os cruzamentos existentes nas linhas do XLSX.
As planilhas também publicam peso com literais numéricos de até 19 casas: 574 das
13.705 células de peso dos snapshots conferidos excedem a escala 13 do lakehouse.

O mantenedor aprovou preservar integralmente as linhas e implementar os cruzamentos
publicados, exibir todas as categorias oficiais de sexo no feminicídio com a nota
metodológica e aplicar arredondamento aos pesos excedentes. A permissão não inclui
publicação externa ou mudança de escala geral do lakehouse.

## Decisão

1. Acrescentar `sinesp_source` 1.0.0 como contrato Silver: identidade por SHA da
   Bronze × aba × linha, literais e tipos das células, todas as medidas e dimensões
   simultâneas e linhagem. Vazios continuam vazios, sem imputação ou limpeza de
   repetições. A origem preservada não executa fórmulas.
2. Números são interpretados com Decimal, sem passagem por float. Pesos são
   normalizados por célula em Decimal(38,13), com ROUND_HALF_EVEN (desempate para
   o par), antes das somas. Literais integrais permanecem em `total_peso_raw` e a
   lista `rounded_fields` identifica as alterações. Contagens fracionárias,
   negativos, valores não finitos e overflow são recusados.
3. Zero oficial continua zero verdadeiro; um peso positivo que resulte em zero
   após arredondamento conserva `rounded_zero`. A regra não arredonda valores
   analíticos novamente a três casas nem aumenta a escala de outras fontes.
4. No modo conjunto, conservar os cruzamentos publicados por evento, medida,
   território e mês. Produzir projeções de subconjuntos reais das linhas; não
   multiplicar marginais. Cada projeção tem coordenadas próprias e dimensões não
   selecionadas em Total; o consumidor seleciona a projeção antes de agregar.
5. A consolidação, cobertura, ausências e somas temporais já aprovadas nas ADRs
   0012/0013/0014/0023 permanecem válidas. Sexo desconhecido não é preenchido por
   diferença; total oficial preenchido permanece disponível mesmo se o sexo
   estiver incompleto. Mudanças metodológicas continuam nas notas.
6. A entrada conjunta grava uma origem canônica isolada por execução, em um
   commit Delta, antes das observações. URI, versão, contrato e contagem de
   arredondamentos entram no resultado de qualidade. Falha não publica a
   tentativa; versões anteriores e originais permanecem preservados.
7. Preservar os seis IDs existentes. Ampliar a seleção para todos os eventos dos
   snapshots conferidos, com classificações próprias para agente, arma, faixa e
   abrangência. Feminicídio expõe Sexo com os valores oficiais e a nota existente.
   Pesquisas institucionais, taxas, novos percentuais e uniões de eventos têm
   contratos próprios e não são autorizados por esta decisão.
8. A API restringe categorias por evento e recusa seleções explícitas sem
   observação na combinação de nível e período solicitada. Uma observação com
   valor ausente continua sendo suporte publicado. As parcelas federais sempre
   vazias conservam o estado não aplicável no detalhe e permanecem excluídas do
   Total conforme a regra anterior.
9. Os fatos Sinesp usam contrato 1.6.0; os demais mantêm a versão anterior. A
   composição delimitada confere a preservação das coordenadas, valores e estados
   existentes, retirando apenas a categoria Total dos eixos novos para essa
   comparação. A substituição não autoriza escrita nem publicação por si só.

## Validação e limites

Ampliação aprovada pelo mantenedor em 18/12/2026, após os apontamentos da revisão:
o percentual por Sexo usa o Total publicado do mesmo recorte nos 13 eventos antes
sem percentual, com o método já utilizado no homicídio (`published_total`). Esta
é a exceção expressa à decisão 7 para esse eixo; os outros eixos e taxas continuam
com seus contratos anteriores. Ausências não são estimadas e denominador ausente
ou zero não produz percentual. O tooltip segue o modelo de Sexo do Censo, com
valores e percentuais recebidos da API, mantendo a categoria Não informado.
O controle de Abrangência com uma categoria fica oculto no portal, preservando a
dimensão na Gold, na API e nas exportações. Links antigos são normalizados no
estado visual, sem apagar ou mudar os dados de origem.

Exigir testes de arredondamento, literal e linhagem, lotes, SHA e datas, fórmulas,
identidade de vítimas completa/incompleta, chave da origem, cruzamentos reais,
ausência de combinações fabricadas e compatibilidade das projeções anteriores.
O pipeline roda no worker Docker; candidatas e versões publicadas são distintas.
Aceite desta ADR não comprova ingestão, Gold, integração, API, exportações ou
portal da nova versão. Cada etapa conserva sua prova específica.

Piloto local de 17/12/2026: arquivo de 2023 e snapshot parcial de 2026 (janeiro a
setembro) conferidos integralmente entre XML original, origem canônica, projeções,
observações e fatos Gold. Confronto SQL separado do modelador também conferiu as
regiões derivadas e a preservação dos seis indicadores anteriores. O piloto não
homologa os outros anos nem representa disponibilização da expansão no portal.

Histórico local de 18/12/2026: os dez snapshots restantes foram processados em
lotes anuais, reutilizando o piloto. Confrontos integrais de origem, projeções,
observações, fatos e regiões sem divergências; os seis indicadores anteriores
preservam suas células. O caso de ES/2015 em roubo de veículo ganhou regressão:
uma UF somente com séries federais não aplicáveis conserva o detalhe sem criar
um Total. Esta é a exclusão já prevista na decisão 8. Os fragmentos históricos
ainda precisam de composição e validação de consumo antes da disponibilização.

Composição local de 18/12/2026: os fragmentos foram reunidos e integrados em uma
candidata isolada, com 31 indicadores Sinesp. As coordenadas, os valores e os
estados dos seis indicadores anteriores foram confrontados integralmente. As
demais fontes conservaram suas versões e células; famílias, universos e séries
também foram preservados. O manifesto passou pela validação das versões Delta
e pelo comando de conferência do release. A candidata permanece validada, sem
ativação; API, exportações e navegador ainda dependem da validação de consumo.

Consumo local de 18/12/2026: 31 eventos conferidos em 115 recortes, com 460 arquivos
JSON/CSV/Parquet/XLSX e 147.229 linhas por formato comparadas com a Gold. A releitura
conferiu valores exatos, estados, códigos, unidades, origem e release, incluindo
valores com 13 casas decimais. Mapas e séries preservaram as células consultadas;
períodos e cruzamentos não publicados foram recusados, assim como exportações
acima do limite. Navegador, famílias, universos, dicionários nominais e séries
mensais de regressão também foram conferidos. É uma matriz de consumo delimitada,
sem ativação ou publicação na beta e sem abertura/renderização no Office.
