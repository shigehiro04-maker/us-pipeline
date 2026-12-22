import pandas as pd,json,os
B=os.path.expanduser('~/米国株分析/'); L=pd.read_csv(B+'fundamentals/fundamentals_latest.csv',keep_default_na=False,na_values=['']).set_index('コード')
T=pd.read_csv(B+'tickers/us_tickers.csv',keep_default_na=False)
d=json.load(open('nas.json'))['data']; print(d.get('asof')); N=pd.DataFrame(d['rows']); N['symbol']=N.symbol.str.strip().str.replace('/','.'); N=N.set_index('symbol'); f=lambda s: pd.to_numeric(s.astype(str).str.replace('[$,%]','',regex=True),errors='coerce')
N['p']=f(N.lastsale);N['ch']=f(N.netchange);N['m']=f(N.marketCap)
pr={}
for c in T.code:
    x=open(B+f'data/prices/{c}.csv').read().strip().splitlines(); pr[c]=(x[-1].split(',')[0],float(x[-1].split(',')[4]))
P=pd.DataFrame(pr,index=['d','c']).T; j=P.join(N[['name','p','ch','m']],how='left'); print('全',len(j),'照合できた',j.p.notna().sum()); j['c']=j.c.astype(float)
e=(j.c/j.p-1).abs(); print('株価の差: <=0.2%',(e<=.002).sum(),' <=2%',(e<=.02).sum(),' >5%',(e>.05).sum()); print(j[e>.05].assign(e=e).sort_values('m',ascending=False).head(50).to_string())
k=j.join(L[['銘柄名','時価総額','指標の出どころ','発行済株式数','PER']]); k['r']=k.時価総額/k.m; z=k[(k.m>0)&k.r.notna()]
print('時価総額の比較',len(z)); 
for s,g in z.groupby('指標の出どころ'): print(s,len(g),'±5%内',(abs(g.r-1)<=.05).sum(),'±20%超',(abs(g.r-1)>.2).sum())
z=z.assign(自前計算=z.c*z.発行済株式数); y=z[z.指標の出どころ=='Yahoo時価総額']; y=y.assign(r2=y.自前計算/y.m); print('Yahoo採用のうち 自前のほうが近い',((y.r2-1).abs()<(y.r-1).abs()).sum(),'Yahooのほうが近い',((y.r2-1).abs()>=(y.r-1).abs()).sum())
print(y.sort_values('m',ascending=False).head(45)[['c','時価総額','m','自前計算','r','r2']].to_string())
print('自前で大きくずれる'); print(z[(z.指標の出どころ=='自前')&(abs(z.r-1)>.2)].sort_values('m',ascending=False).head(45)[['name','c','時価総額','m','r','PER']].to_string())
z.to_csv('us_mcap_check.csv',encoding='utf-8-sig')
