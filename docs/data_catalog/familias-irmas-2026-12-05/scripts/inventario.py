import json, collections, sys, itertools, os
S=sys.argv[1]; R=os.environ.get('ODB_ROOT', '.').rstrip('/') + '/'  # raiz do repositório ops
idx=json.load(open(R+'data/logs/dimensionamento-sidra-20261202/indice-entradas-dimensionamento.json'))
desc={}
for p in idx:
    d=json.load(open(R+p)); desc[str(d['Id'])]=d
nav=json.load(open(S+'/portal_navigation.json'))
kpis=[]
for t in nav['themes']:
    for s in t['subthemes']:
        for k in s['kpis']:
            kpis.append((t['theme_id'],t['label'],s['subtheme_id'],s['label'],k))
tabs=sorted({k['source']['source_table_id'] for *_,k in kpis},key=int)
missing=[t for t in tabs if t not in desc]
print('KPIs',len(kpis),'tabelas',len(tabs),'sem descritor',len(missing))
# por tabela
T={}
for tid in tabs:
    d=desc[tid]
    T[tid]=dict(pesq=d['Pesquisa'],assunto=d['Assunto'],tipo=d['TipoPeriodo'],nome=d['Nome'],
      cls={str(c['Id']):c['Nome'] for c in d['Classificacoes']},
      clsn=frozenset(c['Nome'].strip().lower() for c in d['Classificacoes']),
      per={str(p['Codigo'] if 'Codigo' in p else p['Id']) for p in d['Periodos']},
      niv=d['SiglasNiveisTerritoriais'],
      var={str(v['Id']):(v['Nome'],v['UnidadeMedida']) for v in d['Variaveis']})
pesq=collections.Counter(T[t]['pesq'] for t in tabs); ass=collections.Counter(T[t]['assunto'] for t in tabs)
print('pesquisas',len(pesq),'assuntos',len(ass))
print('top pesquisas',pesq.most_common(15))
# KPI -> familia (pesquisa, var id, unidade, tipo periodo)
fam=collections.defaultdict(list)
for th,thl,sid,sl,k in kpis:
    tid=k['source']['source_table_id']; vid=k['source']['source_variable_id']; t=T[tid]
    unit=t['var'].get(vid,(None,k.get('unit')))[1]
    fam[(t['pesq'],vid,unit,t['tipo'])].append((tid,k['kpi_id']))
sizes=collections.Counter(len({x[0] for x in v}) for v in fam.values())
multi={f:v for f,v in fam.items() if len({x[0] for x in v})>1}
print('familias',len(fam),'com >1 tabela',len(multi),'KPIs em familias multi',sum(len(v) for v in multi.values()))
print('dist tabelas/familia',sorted(sizes.items())[:20])
# relações entre pares de tabelas na familia
rel=collections.Counter(); exemplos=collections.defaultdict(list)
famclass=collections.Counter()
for f,v in multi.items():
    ts=sorted({x[0] for x in v},key=int)
    kinds=set()
    for a,b in itertools.combinations(ts,2):
        A,B=T[a]['clsn'],T[b]['clsn']; pa,pb=T[a]['per'],T[b]['per']
        ov=bool(pa&pb)
        if A==B: k='mesmas_classif_'+('periodos_sobrepostos' if ov else 'periodos_disjuntos(serie/edicao)')
        elif A<B or B<A:
            k='marginal_de_cruzamento' if ov else 'marginal_periodos_disjuntos'
        elif len(A^B)==2 and len(A&B)==len(A)-1 and len(A)==len(B):
            k='irma_troca_1_classif(ADR-0018)' if ov else 'irma_troca_1_classif_periodos_disjuntos'
        else: k='irma_recortes_distintos' if ov else 'irma_recortes_distintos_periodos_disjuntos'
        rel[k]+=1; kinds.add(k)
        if len(exemplos[k])<4: exemplos[k].append((f[0][:40],f[1],a,sorted(A),b,sorted(B)))
    famclass[' + '.join(sorted(kinds))]+=1
print('\nrelacoes entre pares:'); [print(f'  {n:6d} {k}') for k,n in rel.most_common()]
print('\nexemplos:')
for k,ex in exemplos.items():
    print('  ##',k)
    for e in ex: print('    ',e)
json.dump({'T':{k:{**v,'cls':v['cls'],'clsn':sorted(v['clsn']),'per':sorted(v['per'])} for k,v in T.items()},
           'fam':{' | '.join(map(str,f)):v for f,v in fam.items()}},open(S+'/inventario.json','w'),ensure_ascii=False)
