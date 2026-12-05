import json,collections,gzip,sys
S=sys.argv[1]
M={
'populacao':['Pessoas','Cor ou raça','Características gerais da população','Características gerais dos indígenas','Terras indígenas','Etnia','Língua falada','Religião','Fecundidade','Nupcialidade','Nupcialidade e fecundidade','Migração','Migração e deslocamento','Emigração','Mortalidade','Território','População e terras indígenas','População residente em áreas costeiras','Razão de dependência','Taxa de crescimento da população','Taxa de fecundidade','Esperança de vida ao nascer','Taxa de mortalidade infantil','Características da pessoa','Registro de nascimento','Registro civil'],
'registro_civil':['Casamentos','Divórcios','Separações','Nascidos vivos','Óbitos'],
'domicilios':['Domicílios','Características do domicílio','Famílias','Responsável pelo domicílio/família','Adequação de moradia'],
'saneamento':['Abastecimento de água','Esgotamento sanitário','Manejo de resíduos sólidos','Manejo de águas pluviais','Gestão municipal de saneamento básico','Coleta seletiva de lixo','Destinação final do lixo','Tratamento de esgoto','Limpeza urbana e Coleta de lixo','Água potável e saneamento','Doenças relacionadas ao saneamento ambiental inadequado'],
'educacao':['Educação','Instrução e Educação','Escolaridade','Frequência escolar','Taxa de alfabetização','Taxa de escolarização','Educação de qualidade'],
'trabalho':['Trabalho','Trabalho e rendimento','Mercado de trabalho','Características adicionais do mercado de trabalho','Outras formas de trabalho','Teletrabalho','Trabalho por meio de plataformas digitais','Trabalho de crianças e adolescentes','Trabalho infantil','População desocupada','Mulheres em trabalhos formais','Rendimento','Rendimento de todas as fontes','Rendimento domiciliar per capita','Rendimento familiar per capita','Rendimento médio mensal','Índice de Gini da distribuição do rendimento','Programas Sociais do Governo','Erradicação da pobreza','Redução das desigualdades','Trabalho decente e crescimento econômico','Igualdade de gênero','Igualdade Étnico-Racial'],
'saude':['Doenças crônicas','Deficiência','Uso de serviço de saúde','Cobertura de plano de saúde','Pré-natal','Saúde da mulher','Violência','Acidentes','Tabagismo','Idosos','Alimentação','Atividade física','Percepção do estado de saúde','Características do trabalho e apoio social','Paternidade e pré-natal do parceiro','Atenção primária à saúde','Higiene e saúde bucal','Uso de álcool','Vida sexual','Crianças com menos de 2 anos','Características do domicílio e serviços domiciliares de saúde','Antropometria','Doenças transmissíveis','Covid-19','Saúde','Boa saúde e bem-estar','Incidência de AIDS','Oferta de serviços básicos de saúde','Prevalência de desnutrição total','Coeficiente de mortalidade por homicídios ou por acidentes de transporte'],
'consumo':['Despesa','Aquisição','Segurança alimentar','Consumo alimentar','Comportamento alimentar','Fome zero e agricultura sustentável'],
'tecnologia':['Tecnologia de informação e comunicação','Internet','Acesso à internet','Acesso a serviços de telefonia'],
'seguranca':['Furto e roubo','Sensação de segurança','Paz, justiça e instituições eficazes'],
'agro':['Características dos estabelecimentos agropecuários ','Características dos produtores agropecuários ','Pecuária','Produção vegetal','Lavouras temporárias','Horticultura','Floricultura','Silvicultura','Extração vegetal','Agroindústria rural','Movimentação financeira','Pessoal ocupado','Valores monetários na agropecuária','Agricultura Familiar','Abate de animais','Leite','Couro','Ovos de galinha','Uso de agrotóxicos','Uso de fertilizantes','Terras em uso agrossilvipastoril','Produção de pescado marítima e continental'],
'industria':['Indústria','Indústria, inovação e infraestrutura'],
'construcao':['Construção civil'],
'comercio':['Comércio','Balança comercial'],
'servicos':['Serviços','Transportes','Alojamento e/ou alimentação','Atividades imobiliárias','Correio e/ou telecomunicações','Informática','Outras atividades de serviços','Serviços empresariais não-financeiros','Empresarial não-financeiro','Serviços prestados às empresas','Serviços audiovisuais','Publicidade','Tecnologia da Informação','Hospedagem','Turismo','Receitas'],
'empresas':['Empresas','Empresas e outras organizações','Unidades locais','Entidades sem fins lucrativos','Fundações e Associações sem fins lucrativos','Organizações da Sociedade Civil','Gastos com Pesquisa e Desenvolvimento - P D'],
'precos':['Índices de preços','Índice de Preços ao Produtor'],
'contas':['Contas Nacionais e Regionais','Produto Interno Bruto per capita','Taxa de investimento','Grau de endividamento','Consumo de energia per capita','Intensidade energética','Participação de fontes renováveis na oferta de energia','Energia limpa e acessível','Parcerias e meios de implementação'],
'meio_ambiente':['Meio ambiente','Biodiversidade','Espécies extintas e ameaçadas de extinção','Espécies invasoras','Áreas protegidas','Queimadas e incêndios florestais','Desertificação e arenização','Emissões de origem antrópica dos gases associados ao efeito estufa','Vida na água','Vida terrestre','Vida útil das reservas minerais','Rejeitos radioativos: geração e armazenamento','Tráfico, criação e comércio de animais silvestres','Gasto público com proteção ao meio ambiente','Comitês de Bacias Hidrográficas','Desenvolvimento sustentável','Cidades e comunidades sustentáveis'],
'gestao':['Geral','Informações básicas municipais','Agenda 21 Local','Existência de conselhos municipais','Articulações interinstitucionais','Patrimônio cultural'],
}
inv=json.load(open(S+'/inventario.json')); T=inv['T']; C=json.load(open(S+'/clusters.json'))
A2M={a:m for m,l in M.items() for a in l}
miss=sorted({v['assunto'] for v in T.values()}-set(A2M)); print('sem macrotema:',miss)
extra=sorted(set(A2M)-{v['assunto'] for v in T.values()}); print('mapeado e inexistente:',extra)
mt=collections.Counter(); mi=collections.Counter(); ms=collections.defaultdict(set); mp=collections.defaultdict(set); ods=0
for t,v in T.items(): mt[A2M[v['assunto']]]+=1; ms[A2M[v['assunto']]].add(v['assunto']); mp[A2M[v['assunto']]].add(v['pesq'])
# indicadores = cluster dividido por assunto
inds=[]
for c in C:
    by=collections.defaultdict(list)
    for t in c['tables']: by[T[t]['assunto']].append(t)
    for a,ts in by.items():
        inds.append(dict(m=A2M[a],a=a,p=c['pesq'],u=c['unit'],tipo=c['tipo'],ts=ts,var=c['var'],ods=any(T[t]['pesq'].startswith(('Objetivos de Desenv','Indicadores de Desenv')) for t in ts)))
for i in inds: mi[i['m']]+=1
print(f"{'macrotema':14s} tabelas indicadores assuntos pesquisas")
for m in M: print(f"{m:14s} {mt[m]:7d} {mi[m]:11d} {len(ms[m]):8d} {len(mp[m]):9d}")
print('indicadores',len(inds),'ODS/IDS (coleção):',sum(i['ods'] for i in inds))
json.dump({'A2M':A2M,'inds':inds},open(S+'/macrotemas.json','w'),ensure_ascii=False)
