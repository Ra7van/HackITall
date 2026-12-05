"""Offline: our MPC pricing (perfect info on rival prices) vs rival policies, one 4-store zone."""
import sys, os, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from spicebot.model import RuleParams, SimStore, simulate, jround, customers_split, willing_units
P=RuleParams(); R=65.57; u=18.4; POP=400; T=int(sys.argv[1]) if len(sys.argv)>1 else 500

def mpc_choose(r, prices, me, react, H=60, remaining=500, grid=16, tw=0.6, pol=None):
    lo, hi = u*1.12, R*0.9
    cands = sorted({int(round(lo+(hi-lo)*i/(grid-1))) for i in range(grid)} | {int(prices[me])})
    best=None
    for c in cands:
        tot=0
        for rv,wt in ((0.0,1-react),(0.6,react)):
            if wt<=0: continue
            ss=[SimStore(i,[0],r[i],float(c if i==me else prices[i]),1.0,i==me,u if i==me else 0,rv,18.0*1.05) for i in range(len(r))]
            if pol:
                for i in range(1,len(r)):
                    k=pol[i-1]
                    if k=='undercut': ss[i].policy='ratio_avg'; ss[i].ratio=0.95; ss[i].floor_price=24
                    elif k=='tft': ss[i].policy='follow'; ss[i].ratio=1.0; ss[i].floor_price=22; ss[i].ceil_price=44
            res=simulate(ss,{0:POP},P,R,min(H,remaining))
            tot+=wt*(res.profit[me]+tw*res.last_profit[me]*max(0,remaining-H))
        if best is None or tot>best[0]: best=(tot,c)
    return best[1]

def run(rival_kind, react, know=False):
    n=4; r=[3.0]*n; prices=[42.0]*n; prof=[0.0]*n; avg=42.0
    for t in range(T):
        if t%3==0:
            pol={'fixed42':['fixed']*3,'undercut':['undercut']*3,'tft':['tft']*3,'mixed':['fixed','undercut','tft']}[rival_kind] if know else None
            prices[0]=mpc_choose(r,prices,0,react,remaining=T-t,pol=pol)
        for j in range(1,n):
            if rival_kind=='fixed42': prices[j]=42
            elif rival_kind=='undercut': prices[j]=max(24, avg*0.95)
            elif rival_kind=='tft': prices[j]=max(22, min(44, prices[0]))   # match our price
            elif rival_kind=='mixed': prices[j]=[42, max(24,avg*0.95), max(22,min(44,prices[0]))][j-1]
        tot=sum(r); sales=[]
        for i in range(n):
            c=customers_split(POP,r)[i]; pool=jround(c*P.dpc); w=willing_units(pool,prices[i],R)
            prof[i]+=w*(prices[i]-(u if i==0 else 18.4)); sales.append((i,w,prices[i]))
        S=[x for x in sales if x[1]>0]
        if len(S)>=2:
            avg=sum(x[1]*x[2] for x in S)/sum(x[1] for x in S)
        for i,w,p in sales:
            F=P.fulfillment_delta(w,w) if w>0 else 0
            Pr=0.05*(avg-p)/avg if (len(S)>=2 and w>0) else 0
            r[i]=min(5,max(0.5,r[i]+F+Pr))
    return prof[0], [round(x,2) for x in r], round(prices[0],1)

for kind in ['undercut','tft','mixed','fixed42']:
    for know in [False, True]:
        t0=time.time(); p,r,pr=run(kind,0.0,know)
        print(f"{kind:9s} know={know} ourProfit={p/1e3:8.0f}k finalRatings={r} ourPrice={pr} ({time.time()-t0:.0f}s)",flush=True)
