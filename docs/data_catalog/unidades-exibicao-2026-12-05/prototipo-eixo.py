from decimal import Decimal
ESC=[(1,''),(10**3,'mil'),(10**6,'milhões'),(10**9,'bilhões'),(10**12,'trilhões')]
def dec(x):  # casas necessárias para representar x exatamente (até 6)
    d=Decimal(repr(x)).normalize(); return max(0,-d.as_tuple().exponent)
def fmt(v,d):
    s=f"{v:,.{d}f}".replace(',','X').replace('.',',').replace('X','.'); return s
def escala_eixo(ticks):
    M=max(abs(t) for t in ticks)
    if M<10_000: return 1,'',max(dec(t) for t in ticks)
    best=None
    for s,n in ESC:
        if s>M: break
        labs=[t/s for t in ticks]; d=max(dec(round(l,6)) for l in labs)
        if d>2: continue
        natural = 1 <= M/s < 1000
        w=max(len(fmt(l,d)) for l in labs)
        key=(d>1, not natural, w, -s)   # prioridade: ≤1 casa, escala natural do topo, largura, escala maior
        if best is None or key<best[0]: best=(key,s,n,d)
    return best[1],best[2],best[3]
casos={'População (pessoas)':[0,50e6,100e6,150e6,200e6],'PIB (R$)':[0,0.5e12,1e12,1.5e12,2e12],
'Faixa estreita (R$)':[1.20e9,1.25e9,1.30e9,1.35e9],'Cruza o milhão (pessoas)':[800e3,900e3,1.0e6,1.1e6],
'Mil pessoas → pessoas':[0,5e6,10e6,15e6],'Pequeno (pessoas)':[0,2000,4000,6000,8000],'Saldo negativo (R$)':[-2e9,-1e9,0,1e9,2e9],
'Teto em 1 trilhão':[0,250e9,500e9,750e9,1000e9]}
for nome,t in casos.items():
    s,n,d=escala_eixo(t); print(f"{nome:26s} → escala '{n or 'unidade'}', {d} casa(s): "+' · '.join(fmt(x/s,d) for x in t))
