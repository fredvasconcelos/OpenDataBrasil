# Dev Log — novidades do Open Data Brasil

A evolução do portal, dos primeiros passos às novidades mais recentes.
Cada entrada destaca o que muda para quem consulta os dados. A situação indicada
vale para a data do registro: **Em teste** ainda não significa disponível na beta.
Quando a mudança chega ao público depois, a entrada ganha a linha **Publicado na beta em …**.

## 20/12/2026 — Acumulados com lacunas preservam os valores disponíveis — validado localmente

- A soma mantém os valores dos meses disponíveis e sinaliza o resultado parcial quando há lacunas.
- Um mês sem dado permanece identificado na sua origem e não apaga os outros períodos da seleção.
- O histórico local dos 31 eventos do Sinesp foi conferido; linhas sem vítimas deixam de bloquear o detalhamento por sexo das demais linhas.

## 18/12/2026 — Revisão completa dos tooltips de sexo no Sinesp — em revisão local

- O mapa mantém o modelo do Censo ao combinar Sexo com Agente, Faixa etária ou Abrangência.
- Seleções parciais de sexo conservam os valores e percentuais fornecidos pela API, sem completar categorias ausentes.
- Os detalhes cruzados aparecem em uma tabela no tooltip quando há espaço; em telas estreitas, a tabela do painel mantém a consulta completa.

## 18/12/2026 — Sexo no Sinesp com o modelo visual do Censo — em revisão local

- O detalhamento por sexo passa a mostrar valores e percentuais sobre o Total publicado, com o modelo de tooltip do Censo Demográfico.
- A categoria Não informado continua explícita, sem redistribuição entre os sexos ou preenchimento de ausências.
- O controle de Abrangência aparece quando há mais de uma categoria; os dados completos permanecem disponíveis na API e nas exportações.

## 18/12/2026 — Consumo do Sinesp conferido — em teste local

- Os 31 eventos foram conferidos na API e no navegador, com os detalhes publicados por sexo, agente, arma, faixa etária e abrangência.
- JSON, CSV, Parquet e Excel preservam valores exatos, estados, códigos e origem nos recortes testados; a precisão de 13 casas foi conferida.
- As regressões das outras fontes passaram. A revisão permanece isolada; o aceite final e a abertura dos arquivos no Office continuam separados.

## 18/12/2026 — Sinesp integrado ao acervo — em teste local

- Os 31 eventos do histórico local foram reunidos em uma candidata com as demais fontes do acervo.
- Os valores anteriores e os metadados das outras fontes foram preservados, com conferência integral da composição.
- A candidata passou pela validação do release. API, exportações e disponibilização no portal aguardam a próxima etapa de testes.

## 18/12/2026 — Histórico do Sinesp — conferido em teste local

- Conferidos os 12 arquivos locais de 2015 a 2026, com os 31 eventos e os detalhes publicados pela fonte.
- Valores originais preservados, pesos normalizados em 13 casas e séries não aplicáveis mantidas no detalhe, fora dos totais.
- O arquivo de 2026 conferido contém janeiro–setembro. A integração ao serviço e a validação no portal seguem em desenvolvimento.

## 17/12/2026 — Detalhamento do Sinesp — em teste local

- Ampliação preparada para os 31 eventos e os detalhes por agente, arma, faixa etária, abrangência e sexo publicados pelo Sinesp.
- A leitura conserva os valores originais e registra o arredondamento dos pesos para 13 casas decimais. Séries não aplicáveis ficam no detalhe e fora dos totais.
- Piloto com dados de 2023 e 2026 conferido; o histórico completo e a disponibilização no portal seguem em desenvolvimento.

## 14/12/2026 — Mapa das contas mantém o zoom — publicado na beta

- Clicar num município ou ampliar o mapa das contas públicas não faz mais o mapa voltar ao enquadramento do estado inteiro.
- O aviso de atualização passa a flutuar sobre o painel, sem deslocar o mapa nem os gráficos enquanto os dados carregam.
- No nível dos municípios, a roda do mouse apenas amplia; a seleção continua pelo clique, como no painel das Estatísticas.

## 14/12/2026 — Painel de contas públicas renovado — publicado na beta

- O painel segue o caminho do dinheiro: onde os recursos chegaram, em que áreas foram aplicados e quem os recebeu.
- A evolução mostra todos os meses publicados desde 2024, com divisórias entre os anos.
- Em telas a partir de 1600 × 851 pixels, o painel cabe inteiro na tela, sem rolagem.

## 14/12/2026 — Temas por pesquisa de origem, com ícones e cores — publicado na beta

- Abaixo da busca das Estatísticas, uma faixa de pesquisas filtra os temas pela origem dos dados, como o Censo ou o Sinesp.
- Cada assunto do catálogo ganhou ícone próprio, e as cores dos temas foram revistas para que temas vizinhos não se confundam.
- Temas e indicadores aparecem em ordem alfabética, e assuntos que se repetiam com o mesmo nome foram reunidos num só.

## 14/12/2026 — Acervo SIDRA revisado chega à beta — publicado na beta

- A beta passa a servir a versão do acervo conferida na prova final local de 13/12.
- Percentuais oficiais do IBGE ficam junto do indicador do valor absoluto correspondente, em vez de aparecer como indicadores separados.
- A cobertura SIDRA continua parcial; as próximas ingestões seguem pausadas durante esse fechamento.

## 13/12/2026 — Revisão funcional aprovada para prova local — em teste local

**Publicado na beta em 14/12/2026.**

- A nova remessa SIDRA passou pela conciliação de dados, exportações e navegação, com conferência do mantenedor.
- A versão atual fica consolidada para a prova final local; a cobertura dos dados continua parcial.
- Novas ingestões estão pausadas durante esse fechamento. Esta etapa não representa publicação na beta.

## 13/12/2026 — Novos recortes municipais e de saúde — em validação local

**Publicado na beta em 14/12/2026.**

- Oito tabelas adicionais ampliam os recortes de saúde bucal, mobilidade urbana, educação e famílias.
- As capturas foram conciliadas com os valores oficiais; a revisão integrada e suas exportações estão em validação.
- A cobertura permanece parcial, com notas de universo, edição e não resposta preservadas.

## 13/12/2026 — Mais dados SIDRA e valores na unidade original — em desenvolvimento e teste local

**Publicado na beta em 14/12/2026.**

- Novas remessas em revisão ampliam dados oficiais de saneamento, condições de vida e emissões, preservando a origem e os recortes anteriores.
- Unidades sem abreviação, como Gigagramas, conservam valores completos também nos eixos, legendas e dicas de leitura.
- Conciliação, exportações e navegação seguem em validação local; a cobertura SIDRA continua parcial.

## 13/12/2026 — Mais 17 tabelas SIDRA — conferidas em revisão local

**Publicado na beta em 14/12/2026.**

- Nova remessa acrescenta 79 medidas e 944.787 observações, preservando os recortes e a origem dos dados anteriores.
- Escolhas de universo e séries mensais foram conferidas, junto de exportações e navegação em computador e celular.
- A ampliação está disponível na revisão local; a cobertura SIDRA continua parcial.

## 12/12/2026 — Mais tabelas e moradores indígenas no catálogo — em validação local

**Publicado na beta em 14/12/2026.**

- Nova remessa reúne 19 tabelas, 40 medidas e 4.790.379 observações, preservando a origem e os recortes anteriores.
- Moradores indígenas em domicílios particulares permanentes ocupados ganham escolha própria de universo, com os totais gerais e quilombolas mantidos separadamente.
- A conferência de consultas, arquivos e navegação continua em andamento; a cobertura SIDRA permanece parcial.

## 12/12/2026 — Novas tabelas e escolhas de universo — em validação local

**Publicado na beta em 14/12/2026.**

- Nova remessa acrescenta 43 tabelas, 107 medidas e 9.441.234 observações ao acervo.
- Famílias e escolhas de universo anteriores são preservadas, com novas opções ligadas às tabelas de origem.
- Valores, estados de disponibilidade e fontes foram conciliados com os dados capturados; a cobertura SIDRA continua parcial.

## 12/12/2026 — Unidade das emissões por tipo de gás — em desenvolvimento

**Publicado na beta em 14/12/2026.**

- Cadastro de Gigagramas preserva a unidade física e os valores publicados nas tabelas de emissões.
- Os dados por tipo de gás seguem em preparação, com detalhamento obrigatório e categorias independentes.

## 12/12/2026 — Rotatividade industrial em recortes mensais — em validação local

**Publicado na beta em 14/12/2026.**

- Novo lote reúne 14.880 observações mensais de duas tabelas de rotatividade na indústria, com recortes por Grande Região e Unidade da Federação.
- Os períodos publicados e a origem de cada célula são preservados na integração.
- A conferência de catálogo e consumo continua em andamento, com cobertura SIDRA parcial.

## 12/12/2026 — Mais recortes estaduais com calendário oficial — em validação local

**Publicado na beta em 14/12/2026.**

- Nova remessa acrescenta 163.323 observações em 67 tabelas já presentes no acervo.
- Os recortes estaduais respeitam os anos publicados para cada indicador, preservando as lacunas da fonte.
- Valores, estados de disponibilidade, famílias e escolhas de universo permanecem preservados; a cobertura SIDRA continua parcial.

## 12/12/2026 — Recortes regionais com universos preservados — em validação local

**Publicado na beta em 14/12/2026.**

- Nova remessa acrescenta 9.017.477 observações de 167 tabelas já presentes no acervo.
- Totais gerais e raízes de universos específicos conservam suas categorias e seus valores oficiais nos novos recortes regionais.
- A ampliação respeita os períodos publicados em cada nível territorial; a cobertura SIDRA continua parcial.

## 12/12/2026 — Mais recortes regionais da SIDRA — em validação local

**Publicado na beta em 14/12/2026.**

- Nova remessa acrescenta 20.472.436 observações em recortes de Grandes Regiões e Unidades da Federação de 1.279 tabelas já presentes.
- Valores, estados de disponibilidade, precisão e origem foram preservados na reconciliação com a base anterior.
- A ampliação continua em andamento, com cobertura parcial do acervo SIDRA.

## 11/12/2026 — Universos oficiais preservados nos recortes — em desenvolvimento

**Publicado na beta em 14/12/2026.**

- Totais gerais e totais de universos específicos permanecem identificados separadamente ao ampliar os recortes territoriais.
- As categorias e os valores publicados conservam sua origem, sem soma entre esses universos.

## 11/12/2026 — Contagens distintas identificadas pelo nome — em desenvolvimento

**Publicado na beta em 14/12/2026.**

- Medidas publicadas como categorias podem conservar seu próprio nome no catálogo.
- Contagens de municípios, cooperativas e catadores permanecem independentes, com a origem preservada.
- A ficha e os arquivos identificam a variável oficial, conservando o código próprio de cada medida.

## 11/12/2026 — Códigos e significados na tabela — em desenvolvimento

**Publicado na beta em 14/12/2026.**

- Indicadores nominais apresentam o código e seu significado juntos, sem escalas de quantidade, classificação por valor ou percentuais dos códigos.
- Filtros, períodos e exportações conservam os dados e os dicionários oficiais.
- A ficha explica a codificação reversível e a preservação dos textos e estados originais.

## 11/12/2026 — Aviso com os períodos indisponíveis — em desenvolvimento

**Publicado na beta em 14/12/2026.**

- Quando parte da seleção tem dados, o aviso de ausência lista somente os períodos indisponíveis informados pela fonte.
- Os valores dos demais períodos e a distinção de sigilo permanecem preservados.

## 11/12/2026 — Novos assuntos organizados no catálogo — em desenvolvimento

**Publicado na beta em 14/12/2026.**

- Dados do entorno dos domicílios, dos serviços e da agropecuária entram nos respectivos temas.
- Novos recortes da Saúde do Escolar preservam o perfil e o contexto familiar investigados pela pesquisa.

## 11/12/2026 — Significância oficial com significado preservado — em desenvolvimento

**Publicado na beta em 14/12/2026.**

- Os símbolos de significância publicados pelo IBGE podem receber códigos reversíveis, acompanhados do significado e da origem oficiais.
- Esses códigos identificam categorias e não permitem somas ou médias. O vínculo com uma medida de comparação aparece somente quando está comprovado.

## 11/12/2026 — Células indisponíveis preservadas — em desenvolvimento

**Publicado na beta em 14/12/2026.**

- Células que a fonte publica sem valor e sem unidade conservam essa ausência, com o original e sua situação preservados.

## 11/12/2026 — Categoria visível na legenda do mapa — em desenvolvimento

**Publicado na beta em 14/12/2026.**

- Nas tabelas sem Total publicado, a legenda conserva o nome da categoria exibida, inclusive com valores abreviados.

## 11/12/2026 — Territórios quilombolas no catálogo — em desenvolvimento

**Publicado na beta em 14/12/2026.**

- A população residente em territórios quilombolas fica em População e demografia, com residência e pertencimento quilombola distintos.

## 11/12/2026 — Continuidade das escolhas de universo — em desenvolvimento

**Publicado na beta em 14/12/2026.**

- Novas tabelas conservam as escolhas de universo e os links já existentes.
- Quando uma tabela passa a integrar uma família, o catálogo oferece seus recortes sem converter valores ou misturar universos.

## 11/12/2026 — Ampliação dos dados SIDRA — em validação local

**Publicado na beta em 14/12/2026.**

- Acervo em revisão com mais de 465 milhões de observações, incluindo percentuais oficiais e novos recortes dos censos e da agropecuária.
- As tabelas preservam categorias sem Total publicado e unidades próprias de cada produto.
- A conferência preserva valores, precisão, sigilo e origem, com as versões anteriores disponíveis.

## 11/12/2026 — População indígena no catálogo — em desenvolvimento

**Publicado na beta em 14/12/2026.**

- Novas tabelas indígenas entram em População e demografia, com os recortes e as definições de cada censo preservados.

## 11/12/2026 — Precisão na ampliação de recortes — em desenvolvimento

**Publicado na beta em 14/12/2026.**

- Novos recortes podem manter valores históricos de tabelas legadas com precisão de 13 casas.
- A conferência exige que os números antigos coincidam com as observações já preservadas.
- A conferência distingue cada categoria. Diferenças interrompem a integração; as versões anteriores continuam disponíveis.

## 10/12/2026 — Ampliação dos recortes existentes — em desenvolvimento

**Publicado na beta em 14/12/2026.**

- Tabelas já presentes podem receber novos recortes territoriais e períodos oficiais, com a mesma identificação.
- A integração preserva valores, precisão, sigilo e origem das células anteriores.
- Coordenadas repetidas ou mudanças de unidade e método interrompem a integração para revisão.

## 10/12/2026 — Inovação e população quilombola no catálogo — em teste local

**Publicado na beta em 14/12/2026.**

- A Pesquisa de Inovação fica em Empresas e organizações, junto das informações de P&D.
- População quilombola integra População e demografia, com os universos oficiais preservados.

## 10/12/2026 — Unidades por produto — em desenvolvimento

**Publicado na beta em 14/12/2026.**

- Produtos agrícolas e florestais podem manter suas unidades oficiais em medidas separadas, com escala explícita para mil frutos na exibição.
- Totais não aplicáveis continuam sem valor numérico; taxas por 100.000 habitantes conservam seu denominador, sem abreviação.
- Valores, sigilo e origem são preservados na integração das novas tabelas.

## 10/12/2026 — Abertura de links e universos — em teste local

**Publicado na beta em 14/12/2026.**

- Links antigos de famílias e opções fora do catálogo usam os níveis e períodos da própria ficha desde a abertura.
- Indicadores que publicam somente Brasil deixam de receber consultas iniciais indevidas por região.

## 10/12/2026 — Novos assuntos no catálogo — em teste local

**Publicado na beta em 14/12/2026.**

- Áreas urbanizadas e desmatamento passam a integrar Meio ambiente.
- Novas tabelas dos censos ficam em Trabalho e rendimento ou População e demografia, conforme o assunto publicado.
- Percentuais oficiais se distinguem no nome da medida; unidades permanecem fora dos qualificadores.

## 10/12/2026 — Respostas textuais com códigos rastreáveis — em teste local

**Publicado na beta em 14/12/2026.**

- Respostas Sim/Não e outras categorias podem receber códigos estáveis com o texto original preservado.
- Dicionários acompanham a conversão e as exportações; códigos de categorias não são somados.
- A preparação das novas versões preserva a restrição de soma das respostas codificadas. Códigos nominais permanecem sem escala ou abreviação.

## 10/12/2026 — Preservação dos recortes em novas remessas — em teste local

**Publicado na beta em 14/12/2026.**

- A integração incremental preserva os recortes acrescentados em remessas anteriores.
- As conferências interrompem candidatas com divergência antes de substituir a versão em revisão.

## 10/12/2026 — Percentuais oficiais do SIDRA — em desenvolvimento

**Publicado na beta em 14/12/2026.**

- Seleção explícita dos percentuais publicados pelo IBGE, preservando valor, unidade e identificação de origem.
- Tabelas já presentes podem receber apenas as medidas percentuais faltantes, preservando os dados anteriores.
- Calendários e estados de sigilo acompanham cada variável; nenhuma categoria é somada para produzir percentuais.

## 10/12/2026 — Continuidade dos links de famílias — em desenvolvimento

**Publicado na beta em 14/12/2026.**

- Novas tabelas irmãs podem acrescentar recortes preservando os identificadores das famílias e opções existentes.
- Links de famílias que passam a integrar um mesmo grupo continuam respondendo com suas opções anteriores, sem duplicar o catálogo.
- Divisões ou perda de membros ficam sinalizadas para revisão.

## 05/12/2026 — Ampliação SIDRA e preparação de lotes maiores — em teste local

**Publicado na beta em 14/12/2026.**

- Acervo ampliado com conferência integral de valores e categorias na revisão local.
- Ajustes na preparação buscam reduzir o uso de memória para permitir as próximas cargas.
- Novas tabelas em preparação; famílias de indicadores e catálogo em camadas seguem a sequência aprovada, ainda fora da beta.


## 04/12/2026 — Recortes nacionais e unidades monetárias — em teste local

**Publicado na beta em 14/12/2026.**

- Valores em Mil Reais usam o intervalo de unidade informado pelo IBGE, sem conversão monetária.
- Novos recortes nacionais em preparação preservam períodos, classificações e ressalvas da fonte, incluindo estatísticas agropecuárias.
- Conferência integral e ajustes para consultar acervos maiores; expansão em teste, ainda fora da beta.


## 03/12/2026 — Acervo SIDRA e cruzamentos — em revisão local

**Publicado na beta em 14/12/2026.**

- Novas tabelas oficiais em teste, com períodos, unidades e ressalvas da fonte.
- Tabela dinâmica conserva até seis classificações nas seleções compartilháveis.
- Conferência em ambiente Docker local; ainda não disponível na beta.

## 02/12/2026 — Mais medidas e atividades industriais — em desenvolvimento

**Publicado na beta em 14/12/2026.**

- Preparação de receitas, custos, empresas e demais medidas da indústria por UF.
- Categorias CNAE 2.0 preservam seções e divisões, com os totais publicados pelo IBGE.
- Divisões CNAE e seleção compartilhável em validação local; ainda não disponível na beta.


## 27/11/2026 — Composição dos repasses por fonte — validada localmente

**Publicado na beta em 14/12/2026.**

- Notas passam a distinguir os registros da CGU do complemento do FPM pelo Tesouro no recorte selecionado.
- Referências explicam como conferir os valores nas fontes e consultar sua composição pela API do portal.
- Validada localmente; ainda não disponível na beta.

## 27/11/2026 — Mais indicadores e contas públicas na beta

**Situação: Publicado na beta.**

- Estatísticas reúne 241 indicadores, 23 a mais que a versão anterior, com os recortes e limites de cobertura disponíveis em cada fonte.
- Contas públicas oferece transferências, pagamentos a favorecidos e execução federal em três lentes separadas, com filtros territoriais e localizadores identificados.
- Exportações em CSV, JSON, Parquet e Excel trazem documentação e rastreabilidade; os indicadores de expansão e os pilotos de execução própria dos entes continuam em preparação.

## 27/11/2026 — Candidata à beta em validação

**Situação: Candidata validada localmente; publicação na beta pendente.**

**Publicado na beta em 27/11/2026.**

- Candidata reúne os 241 indicadores do N2, as três lentes federais das contas e as exportações com documentação.
- Botões de entrada dos blocos preservam as cores do Design System ao passar o mouse e pressionar, nos temas claro e escuro.
- Indicadores de expansão e piloto de execução própria dos entes continuam fora desta publicação.

## 27/11/2026 — Piloto de despesas de Guarabira e da Paraíba

**Situação: Amostras em avaliação, sem indicadores disponíveis no portal.**

- Fontes oficiais municipais e estaduais identificadas, com documentação dos campos e limites de cobertura.
- Amostra de Guarabira conferida com a tabela de origem; recorte estadual conferido quanto a período, valores e paginação.
- Planejamento dos futuros indicadores de orçamento municipal por origem federal, estadual e própria, destinação por área e aplicação; a rastreabilidade depende de prova e contratos, com a revisão jurídica, econômica e contábil registrada como etapa futura de preparação da versão oficial.

## 27/11/2026 — Localização orçamentária e execução dos entes

**Situação: Em validação local, sem publicação na beta.**

- Preparação do localizador orçamentário original da CGU, preservando UF, município, registros nacionais e campos sem informação.
- Reconciliação das seis fases com a execução federal existente, sem atribuir aplicação efetiva ao recebedor.
- Plano de inserção da execução própria de estados e municípios, com inventário de fontes oficiais e critérios para pilotos.

## 27/11/2026 — Pagamentos a favorecidos e execução federal

**Situação: Em teste local.**

**Publicado na beta em 27/11/2026.**

- Consulta de pagamentos por estado e município da sede cadastral, com busca de favorecidos pessoa jurídica.
- Execução federal com empenhado, liquidado, pago e três valores de restos a pagar separados, com detalhamentos e filtros compartilháveis.
- Limites territoriais e de cobertura explícitos: a aplicação posterior pelo recebedor e a localização da execução federal ainda dependem de vínculos oficiais.

## 26/11/2026 — Dicionários e arquivos exportados com rastreabilidade

**Situação: Em desenvolvimento e testes locais.**

**Publicado na beta em 27/11/2026.**

- Integração das fichas, códigos, fontes, métodos e informações auxiliares aos arquivos exportados, mantendo as lacunas documentais identificadas.
- Excel com apresentação, dados, metadados, dicionário, fontes e métodos; códigos e valores decimais textuais preservados junto aos valores numéricos auxiliares.
- Preparação dos 50 indicadores de expansão e suporte à consulta das idades adicionais da tabela de nascidos vivos, com proteção contra dupla contagem.

## 26/11/2026 — Leitura do painel de contas

**Situação: Em teste local.**

**Publicado na beta em 27/11/2026.**

- O painel de contas ganhou o mesmo visual do painel de estatísticas: barra lateral, mapa e faixa da fonte iguais, e cartões mais baixos. Em telas largas, tudo cabe numa só tela, com o mapa sobre a evolução e a distribuição sobre os recebedores.
- Cada bloco tem o botão i com as notas sobre os dados. A tabela de recebedores calcula o % de cada favorecido, mostra subtotal e total e pode ser ordenada por nome ou por valor.
- Nos dois painéis, a ação de limpar a seleção fica junto aos filtros.

## 26/11/2026 — Navegação por bloco e contas mais fáceis de explorar

**Situação: Em teste local.**

**Publicado na beta em 27/11/2026.**

- Escolha Estatísticas oficiais ou Contas públicas no Início e veja os indicadores desse bloco.
- Limpe os filtros de uma vez. Nas contas, cartões e recebedores acompanham a área e o período escolhidos, sem a página desaparecer durante a atualização.
- Painel reorganizado com mapa, evolução, distribuição e recebedores; todas as áreas podem ser consultadas na lista.
- A aplicação posterior pelo recebedor ainda não está disponível; os cartões explicam essa lacuna.

## 26/11/2026 — Dicionários e exportação com métodos explícitos

**Situação: Documentação em revisão.**

**Publicado na beta em 27/11/2026.**

- Inventário dos indicadores com fontes, unidades, categorias e lacunas de definição; revisão de códigos e base legal das contas, com exercício identificado.
- Proposta de Excel com a identidade do portal, apresentação e tabelas com filtros, reunindo dados, metadados, dicionário, fontes e métodos.
- Pesquisa metodológica ainda parcial; os modelos demonstrativos e o futuro guia ainda não foram integrados ao portal.

## 26/11/2026 — Entender os campos das contas públicas

**Situação: Em teste.**

**Publicado na beta em 27/11/2026.**

- Acesse os dicionários e o glossário oficiais junto às fontes do painel e da
  ficha do recebedor, com a referência histórica identificada separadamente.

## 25/11/2026 — Comparar a mesma época em diferentes anos

**Situação: Em teste.**

**Publicado na beta em 27/11/2026.**

- Compare meses, trimestres ou anos, conforme a disponibilidade de cada indicador.
  Onde a soma é permitida, reúna a mesma parte de vários anos em uma barra.
- Veja avisos quando o acumulado tiver dados parciais, com indicação dos períodos
  que faltam.
- Consulte o método pelo botão “i”, com cores de aviso e indicação dos períodos
  sem valor. A leitura em telas largas foi corrigida.

## 24/11/2026 — Contas públicas e avisos mais claros

**Situação: Em teste.**

**Publicado na beta em 27/11/2026.**

- Novo painel de contas públicas: recursos por território e área, evolução dos
  valores e detalhes dos recebedores apresentados no painel.
- Avisos amarelos e vermelhos ajudam a reconhecer dados parciais e detalhes
  indisponíveis na consulta.

## 22/11/2026 — Um painel mais fácil de ler

**Situação: Disponível na beta.**

- Melhor aproveitamento de telas grandes, textos mais legíveis e tabelas com
  unidades mais visíveis.
- Melhorias no uso pelo teclado e na adaptação a diferentes tamanhos de tela.

## 20/11/2026 — Percentuais com a base de comparação clara

**Situação: Disponível na beta.**

- Tabelas e gráficos mostram a participação das categorias no grupo correspondente,
  ajudando a interpretar a composição dos dados.

## 19/11/2026 — Consultas mais ágeis

**Situação: Disponível na beta.**

- Melhorias no carregamento do painel, nas consultas por município e nas
  exportações do recorte escolhido.

## 18/11/2026 — Código aberto e transparência sobre o uso

**Situação: Disponível na beta e no repositório público.**

- O código do projeto se torna público, com orientações para relatar erros.
- A página Métricas apresenta contagens gerais de acesso ao portal, sem identificar
  os visitantes.

## 17/11/2026 — Mais dados de economia, saúde e alimentação

**Situação: Em teste.**

**Publicado na beta.**

- Acréscimo de 23 indicadores sobre economia e comércio exterior, saúde e segurança
  alimentar, respeitando os períodos e territórios de cada fonte.

## 16/11/2026 — Celular, períodos e tabelas personalizáveis

**Situação: Desenvolvimento.**

**Publicado na beta.**

- Navegação adaptada ao celular, com acesso a mapa, gráfico e tabela.
- Seleção de vários períodos, comparação entre anos, acumulados permitidos e
  organização dos campos nas linhas e colunas da tabela.

## 14/11/2026 — Escolher os detalhes da consulta

**Situação: Desenvolvimento.**

**Publicado na beta.**

- Filtros permitem escolher categorias, como sexo, idade ou produtos, entre as
  opções disponíveis em cada indicador.

## 12/11/2026 — Saúde, segurança e dados ao longo do ano

**Situação: Desenvolvimento.**

**Publicado na beta.**

- Inclusão de dados de óbitos do Ministério da Saúde e de seis indicadores de
  registros policiais do Ministério da Justiça.
- Consulta por mês, trimestre, semestre ou ano nos indicadores que permitem
  essas opções.

## 11/11/2026 — Um catálogo com 20 temas

**Situação: Desenvolvimento.**

**Publicado na beta.**

- O catálogo se amplia para áreas como educação, trabalho, renda, saúde e
  agropecuária, além dos dados populacionais.

## 06/11/2026 — O primeiro portal

**Situação: Desenvolvimento.**

**Publicado na beta.**

- Primeira versão com mapa, gráfico de evolução, tabela e exportação de dados,
  permitindo explorar indicadores por território e período.

## 03/11/2026 — Os primeiros passos

**Situação: Desenvolvimento.**

**Publicado na beta.**

- Início do projeto com dados oficiais de população do IBGE e conferência dos
  números na fonte.
