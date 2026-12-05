import json, polars as pl, os, sys, time
inv=json.load(open('/s/inventario.json'))
tabs=sorted(inv['T'],key=int); out=[]; err={}
t0=time.time()
ORDER=['brasil','regiao','uf','municipio']
for i,t in enumerate(tabs):
    base=f'/work/t{t}/lakehouse/gold/'
    try:
        b=pl.scan_delta(base+'dim_breakdown').filter(pl.col('non_total_count')==0).select('breakdown_key')
        o=(pl.scan_delta(base+'indicator_observation')
           .join(b,on='breakdown_key',how='semi')
           .select('level_id','geography_key','period','source_variable_id','value','value_status','unit'))
        lv=o.select('level_id').unique().collect()['level_id'].to_list()
        pick=next((l for l in ORDER if l in lv), sorted(lv)[0] if lv else None)
        if pick is None: continue
        df=o.filter(pl.col('level_id')==pick).collect()
        df=df.with_columns(pl.lit(t).alias('table'),pl.col('value').cast(pl.Utf8))
        out.append(df)
    except Exception as e:
        err[t]=str(e)[:200]
    if i%500==0: print(i,round(time.time()-t0,1),flush=True)
res=pl.concat(out,how='vertical_relaxed')
res.write_parquet('/s/totais.parquet')
json.dump(err,open('/s/totais-erros.json','w'))
print('linhas',res.height,'erros',len(err),'s',round(time.time()-t0,1))
