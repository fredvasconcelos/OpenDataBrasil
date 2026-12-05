import json, polars as pl, collections, itertools
inv=json.load(open('/s/inventario.json')); T=inv['T']; fam=inv['fam']
tot=pl.read_parquet('/s/totais.parquet').filter(pl.col('value').is_not_null())
# mapa (tabela,var) -> {(geo,period): float}
M=collections.defaultdict(dict)
for r in tot.select('table','source_variable_id','geography_key','period','value').iter_rows():
    M[(r[0],r[1])][(r[2],r[3])]=float(r[4])
class UF:
    def __init__(s): s.p={}
    def f(s,x):
        s.p.setdefault(x,x)
        while s.p[x]!=x: s.p[x]=s.p[s.p[x]]; x=s.p[x]
        return x
    def u(s,a,b): s.p[s.f(a)]=s.f(b)
stats=collections.Counter(); clusters=[]; pairs=collections.Counter()
for key,members in fam.items():
    pesq,vid,unit,tipo=key.split(' | ')
    ts=sorted({m[0] for m in members},key=int)
    uf=UF(); [uf.f(t) for t in ts]
    for a,b in itertools.combinations(ts,2):
        A,B=M.get((a,vid),{}),M.get((b,vid),{})
        common=set(A)&set(B)
        if not common: pairs['sem_sobreposicao']+=1; continue
        ok=all(abs(A[k]-B[k])<=max(1e-9,abs(A[k])*0.001) for k in common)
        if ok: uf.u(a,b); pairs['total_igual']+=1
        else: pairs['total_diferente']+=1
    groups=collections.defaultdict(list)
    for t in ts: groups[uf.f(t)].append(t)
    for g in groups.values():
        cls=collections.Counter(c for t in g for c in T[t]['clsn'])
        clusters.append(dict(pesq=pesq,var=vid,unit=unit,tipo=tipo,tables=g,
            assunto=collections.Counter(T[t]['assunto'] for t in g).most_common(1)[0][0],
            cls_union=sorted(cls), combos=[sorted(T[t]['clsn']) for t in g],
            kpis=[m[1] for m in members if m[0] in g],
            sem_total=[t for t in g if (t,vid) not in M]))
print('pares:',dict(pairs))
n=len(clusters); multi=[c for c in clusters if len(c['tables'])>1]
print('indicadores consolidados (clusters):',n,' com >1 tabela:',len(multi),' KPIs absorvidos:',sum(len(c['kpis']) for c in multi))
print('dist tabelas/cluster',sorted(collections.Counter(len(c['tables']) for c in clusters).items())[:15])
print('dist classif na uniao (multi)',sorted(collections.Counter(len(c['cls_union']) for c in multi).items())[:20])
json.dump(clusters,open('/s/clusters.json','w'),ensure_ascii=False)
# exemplos grandes
for c in sorted(multi,key=lambda c:-len(c['tables']))[:8]:
    print(len(c['tables']),c['pesq'][:45],'v'+c['var'],c['unit'],'|',c['assunto'],'|',len(c['cls_union']),'classif:',', '.join(c['cls_union'][:10]))
