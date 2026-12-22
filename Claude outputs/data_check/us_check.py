"""米国版の全銘柄データ点検（読み取りだけ。本番のデータは変えない）"""
import pandas as pd,numpy as np,glob,os,json
B=os.path.expanduser('~/米国株分析/'); F=B+'fundamentals/'
R=lambda p:pd.read_csv(p,low_memory=False,dtype={0:str},keep_default_na=False,na_values=[''])
L=R(F+'site_usd/fundamentals_latest.csv').set_index('コード'); Y=R(F+'site_usd/fundamentals_by_year.csv'); Q=R(F+'site_usd/fundamentals_by_quarter.csv')
T=R(B+'tickers/us_tickers.csv'); S=pd.read_parquet(B+'data/ai_yosou/ext/sec.parquet'); SQ=R(F+'shares_quote.csv').set_index('コード'); sp=pd.read_parquet(B+'data/ai_yosou/ext/splits.parquet')
out=[]
def add(c,k,i,o,r,n=''): out.append(dict(コード=c,銘柄名=L['銘柄名'].get(c,''),区分=k,項目=i,サイト=o,照合先=r,比=(o/r if isinstance(o,(int,float)) and isinstance(r,(int,float)) and r else None),時価総額=L['時価総額'].get(c),備考=n))
# 株価
last={};pr=[]
for c in T.code:
    p=B+f'data/prices/{c}.csv'
    if not os.path.exists(p): add(c,'株価','ファイルなし','','');continue
    d=pd.read_csv(p); d.columns=['d','o','h','l','c','v'][:len(d.columns)]
    last[c]=(d.d.iloc[-1],d.c.iloc[-1])
    if (d[['o','h','l','c']]<=0).any().any() or d.c.isna().any(): add(c,'株価','0以下・空','','')
    if d.d.duplicated().any(): add(c,'株価','日付重複','','')
    bad=((d.c>d.h*1.005)|(d.c<d.l*.995)|(d.h<d.l)).sum()
    if bad: add(c,'株価','四本値の矛盾',int(bad),'')
    x=d.tail(260); r=x.c/x.c.shift(); j=x[((r>3)|(r<1/3))]
    for _,w in j.iterrows(): add(c,'株価','1日で3倍超・1/3未満',float(r[_]),'',w.d+f' 出来高{w.v}')
D=max(v[0] for v in last.values()); print('最新日',D,'銘柄',len(T),'株価',len(last))
for c,(d,p) in last.items():
    if d<D: add(c,'株価','最新日が古い',d,D)
    if c in L.index and abs(L['株価'][c]/p-1)>.001: add(c,'株価','財務表の株価≠終値',float(L['株価'][c]),float(p))
# SEC
f={'売上高':'rev','営業利益':'op','当期純利益':'ni','総資産':'ta','自己資本':'eq'}
S['endD']=pd.to_datetime(S.end); stat={}
def cmp(df,dc,form,kind):
    s=S[S.form==form].sort_values('filed').drop_duplicates(['code','end'],keep='last')
    g={c:x for c,x in s.groupby('code')}
    for _,r in df.iterrows():
        c=r['コード']
        if c not in g or r['財務の通貨']!='USD': continue
        x=g[c]; dd=(x.endD-pd.Timestamp(r[dc])).abs(); i=dd.idxmin()
        if dd[i].days>10: continue
        ta=x.ta[i]
        for k,v in f.items():
            a,b=r[k],x[v][i]
            if pd.isna(a) or pd.isna(b): continue
            st=stat.setdefault((kind,k),[0,0,0]); st[0]+=1
            m=max(abs(b),1e5 if k not in('当期純利益','営業利益') else 1e5)
            e=abs(a-b)/m
            if e>.01: st[1]+=1
            if e>.10: st[2]+=1; add(c,kind,k,float(a),float(b),f"{r[dc]} 提出{x.filed[i]}")
Ys=Y.sort_values('決算期',ascending=False); Ys['n']=Ys.groupby('コード').cumcount()
cmp(Ys[Ys.n==0],'決算期','10-K','年次_直近'); cmp(Ys[Ys.n>0],'決算期','10-K','年次_過去')
Qs=Q.sort_values('四半期末',ascending=False); Qs['n']=Qs.groupby('コード').cumcount()
cmp(Qs[Qs.n==0],'四半期末','10-Q','四半期_直近'); cmp(Qs[Qs.n>0],'四半期末','10-Q','四半期_過去')
print('項目 比較数 1%超 10%超'); [print(k,v,round(100*(1-v[1]/v[0]),1)) for k,v in stat.items()]
# 古さ
k=S[S.form=='10-K'].groupby('code').agg(end=('end','max'),filed=('filed','max')); q=S.groupby('code').agg(end=('end','max'),filed=('filed','max'))
for c in L.index:
    if c in k.index and (pd.Timestamp(k.end[c])-pd.Timestamp(L['決算期'][c])).days>20: add(c,'決算が古い','年次',L['決算期'][c],k.end[c],'提出'+k.filed[c])
    if c in q.index and pd.notna(L['最新四半期'][c]) and (pd.Timestamp(q.end[c])-pd.Timestamp(L['最新四半期'][c])).days>20: add(c,'決算が古い','四半期',L['最新四半期'][c],q.end[c],'提出'+q.filed[c])
# 株数
s=S[S.sh>0].sort_values('filed').drop_duplicates('code',keep='last').set_index('code'); n=0
for c in L.index.intersection(s.index):
    a=SQ['発行済株式数(全種類)'].get(c); b=s.sh[c]
    if pd.isna(a): a=L['発行済株式数'][c]
    if pd.isna(a): continue
    n+=1; z=sp[(sp.code==c)&(sp.date>s.filed[c])]; b=b*z.ratio.prod() if len(z) else b
    if a/b>1.5 or a/b<.67: add(c,'株数','発行済株式数',float(a),float(b),'提出'+s.filed[c]+(' 分割'+str(z.values.tolist()) if len(z) else ''))
print('株数の比較',n)
# 整合
def rel(a,b): return abs(a-b)/abs(b) if b else 0
for c,r in L.iterrows():
    m=r['時価総額']; same=r['財務の通貨']=='USD'
    if pd.notna(m) and pd.notna(r['発行済株式数']) and rel(m,r['株価']*r['発行済株式数'])>.05: add(c,'計算','時価総額≠株価×株数',float(m),float(r['株価']*r['発行済株式数']),'通貨'+str(r['財務の通貨']))
    if same:
        for a,b in (('PER','当期純利益'),('PBR','自己資本'),('PSR','売上高')):
            if pd.notna(r[a]) and pd.notna(r[b]) and pd.notna(m) and r[b]>0 and abs(r[a]-m/r[b])>max(.02,.02*r[a]): add(c,'計算',a,float(r[a]),float(m/r[b]))
        if pd.notna(r['EPS']) and pd.notna(r['PER']) and r['EPS']>0 and r['PER']>0 and not .5<r['株価']/r['EPS']/r['PER']<2: add(c,'計算','PERとEPSの不一致',float(r['PER']),float(r['株価']/r['EPS']))
    if r['配当利回り(%)']>25: add(c,'範囲','配当利回り25%超',float(r['配当利回り(%)']),'')
    if pd.notna(r['PER']) and 0<r['PER']<1: add(c,'範囲','PER1倍未満',float(r['PER']),'')
    if r['総資産']<0 or r['売上高']<0: add(c,'範囲','売上・総資産マイナス',float(r['売上高']),float(r['総資産']))
    if pd.notna(r['総資産']) and pd.notna(r['自己資本']) and r['自己資本']>r['総資産']*1.01: add(c,'範囲','自己資本＞総資産',float(r['自己資本']),float(r['総資産']))
o=pd.DataFrame(out); o.to_csv('us_issues.csv',index=False,encoding='utf-8-sig')
print(o.groupby(['区分','項目']).agg(件数=('コード','size'),銘柄=('コード','nunique')).to_string())
for (a,b),g in o.groupby(['区分','項目']): print('\n#',a,b); print(g.sort_values('時価総額',ascending=False).head(14)[['コード','銘柄名','サイト','照合先','比','備考']].to_string(index=False,max_colwidth=45))
