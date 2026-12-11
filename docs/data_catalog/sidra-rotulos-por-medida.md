# Rótulos por medida e recortes publicados

Conferência de 10/12/2026, seguindo a orientação do mantenedor de 08/12.

O objetivo vem da variável oficial; os recortes vêm das classificações do descritor.
A unidade descreve o valor e não é usada como qualificador. Ano isolado também não
identifica um recorte: diferenças apenas de edição continuam pendentes de prova de série.
Os títulos completos e os nomes oficiais permanecem na fonte, na ficha e na busca.

## Precisão dos fatos classificados — 11/12

Na elevação exata de fatos legados de seis para treze casas, a reconciliação usa
território, período e todas as classificações da célula, com a mesma extração de
categorias do modelador. Troca de categorias, recortes incompletos, duplicações
ou valores diferentes interrompem a integração. Igualdade de somas não substitui
essa prova; não há preenchimento de células ou mudança de valor.

## Medidas representadas por categorias — 11/12

Uma classificação contratada como tipo de medida pode usar o nome literal da
categoria como título do indicador (`measure_category_labels: true`, D-R2 caso 2).
A descrição conserva variável e categoria completas; IDs, unidade e origem permanecem.
O comportamento anterior continua quando essa opção não foi explicitamente contratada.

Na tabela SIDRA 1236, a variável 2594 tem contexto municipal, mas a classificação
12978 contém contagens de municípios (121020–121023), cooperativas/associações
(121024) e catadores (121025). Cada categoria é uma medida independente, sem soma
ou codificação nominal de quantidades. O título literal identifica o que foi contado;
não transforma cooperativas ou pessoas em municípios. Não se cria um Total entre
essas medidas, nem uma família por semelhança dos códigos.

Na serialização do catálogo, da ficha e das exportações, `source_variable_id` cita
a variável oficial (`2594`), enquanto o indicador conserva a chave da medida
(`sidra_t1236_v2594_m121024`). A resolução exige o namespace nativo, a tabela,
o indicador e o conceito exatos do contrato D-R2. Os metadados internos e as
observações Delta permanecem preservados; outros identificadores não são reescritos.

O SIDRA pode dar o mesmo nome à variável básica e à derivada percentual. Quando o contrato
D-5 comprova a derivada oficial com unidade %, o rótulo de consulta usa `Percentual oficial:`
antes do nome original, quando o nome ainda não identifica o percentual. É identificação da medida,
sem fórmula nova, denominador inferido ou alteração dos valores. A ficha de origem
conserva o nome original da variável. Unidade % sozinha não autoriza essa reescrita.

Na curadoria de macrotemas, foram conferidos os descritores oficiais: Atividade trata
condição de atividade, ocupação e rendimento nos censos; Deslocamento trata mobilidade
para estudo e trabalho. Entram em Trabalho e rendimento e População e demografia,
respectivamente. Desmatamento do Cerrado, Desmatamento nos Biomas e Áreas Urbanizadas do
Brasil tratam áreas físicas e cobertura do solo, e entram em Meio ambiente. São relações
de catálogo, sem soma entre tabelas ou alteração dos universos estatísticos.

## Assuntos acrescentados em 10/12 — segunda seleção

`População quilombola` entra em População e demografia. O rótulo do assunto e os
universos censitários permanecem publicados como na fonte, sem unir universos.

`Geral / Pesquisa de Inovação` entra em Empresas e organizações, onde já está o
assunto Gastos com Pesquisa e Desenvolvimento. Os descritores das tabelas 5618,
5925/5927, 5940–5943 e 6486/6493/6495/6497–6500 identificam empresas, inovação,
financiamento e pessoal de P&D. A pesquisa abrange indústria, eletricidade/gás e
serviços selecionados, conforme a
[descrição oficial da PINTEC](https://www.ibge.gov.br/estatisticas/multidominio/ciencia-tecnologia-e-inovacao/2054-np-pesquisa-de-inovacao/9141-pesquisa-de-inovacao.html).
O enquadramento do catálogo mantém o nome da pesquisa e as classificações CNAE
originais, sem harmonização entre CNAE 1.0 e 2.0 ou soma de edições.

## Assunto acrescentado em 11/12 — população indígena

`População indígena` entra em População e demografia, junto dos assuntos indígenas
já cadastrados. É o assunto literal dos descritores das tabelas 9953, 10213,
10224, 10228, 10233, 10245 e 10250. Os recortes por localidades, terras indígenas
e unidades de conservação mantêm seus nomes e notas oficiais. O enquadramento
não transforma pertencimento territorial em autodeclaração, não soma unidades
de conservação sobrepostas e não equipara os universos de 2010 e 2022.

## Assunto acrescentado em 11/12 — territórios quilombolas

`Territórios quilombolas` entra em População e demografia. O descritor da tabela
9765 identifica população residente nesses territórios, total e quilombola, por
grupo de idade e sexo. Residência no território e pertencimento quilombola
continuam conceitos distintos: o catálogo não transforma um no outro nem soma
territórios ou percentuais. Os rótulos e denominadores oficiais são preservados.

## Unidade omitida em célula indisponível — 11/12

Nas tabelas 9856/9862, a resposta oficial para determinadas células de 2010
traz `V=...` com `MC` e `MN` vazios. O adaptador aceita somente essa combinação
para variável já contratada e unidade prevista não vazia. Conserva os campos
vazios e o estado indisponível, sem criar unidade ou valor. Zero, sigilo, não
aplicável, variável desconhecida, campos ausentes ou unidade divergente continuam
recusados. O contrato de unidades por produto permanece independente.

## Assuntos acrescentados em 11/12 — quarta composição

O enquadramento conserva os assuntos literais e a pesquisa oficial:

| Assunto | Macrotema | Prova no descritor SIDRA |
|---|---|---|
| Aglomerado subnormal | Domicílios e famílias | 1424: domicílios ocupados e tipo de setor, somente municípios com presença identificada de aglomerados |
| Faces de logradouros | Domicílios e famílias | 10088: faces de quadra na Pesquisa Urbanística do Entorno dos Domicílios, em setores selecionados |
| Serviços prestados às famílias | Serviços | 2610: resultados das atividades econômicas da PAS, CNAE 2.0 |
| Características básicas | Saúde | 3666: perfil dos escolares investigados na PeNSE |
| Escolaridade materna e paterna | Saúde | 3679: contexto dos escolares segundo instrução dos pais, na PeNSE |
| Contexto familiar | Saúde | 3693: refeições com pais ou responsáveis, na PeNSE |
| Confederação da Agricultura e Pecuária do Brasil (CNA) | Agropecuária | 6962/6963: estabelecimentos e área no Censo Agropecuário |

A PeNSE segue o enquadramento aprovado: escola em Educação, segurança em Segurança
e os demais assuntos em Saúde. Instrução dos pais é contexto familiar dos escolares,
sem equivaler a uma estimativa geral de escolaridade dos adultos. O recorte histórico
de aglomerados e os setores de 2022 mantêm definições e coberturas distintas. Na 10088,
zeros fora dos perímetros individualizados não comprovam informação sobre toda a área
externa. CNA é o assunto/classificação do Censo, cujo produtor permanece o IBGE.
Nenhum enquadramento altera valores, famílias, unidades ou denominadores.

## Raízes publicadas que coexistem com o Total

Uma tabela pode publicar o Total geral de municípios e, ao lado, o Total do universo
com determinado serviço. O contrato `independent_roots` declara por classificação
os IDs oficiais que já coexistem com o Total; não os transforma em filhos dele.
Na 187, a raiz 120911 conserva o Total geral de municípios, enquanto 120912 continua
sendo o Total da partição de existência de catadores nas unidades de disposição.

Cada ID declarado precisa existir no topo oficial, no mesmo nível do Total, sem
repetir o Total ou declarar seus descendentes. Classificação ausente do fato,
IDs desconhecidos/duplicados ou tipos inválidos são recusados. Sem declaração,
o comportamento anterior permanece. Partições, somabilidade, variáveis e fatos
não mudam; preservar as raízes não autoriza somar ou encadear universos.

Para ampliar coordenadas de tabelas presentes, a declaração deve conservar as raízes
da base e passar pela comparação semântica integral antes da captura. Prova do
schema físico e disjunção das novas chaves continuam obrigatórias antes de integrar.
