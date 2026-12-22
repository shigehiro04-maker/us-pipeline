"""SECの数字と10%超ちがう銘柄について、サイトの値がSEC提出書類のどこかの項目・期間に載っているかを調べる"""
import pandas as pd,requests,time,os,sys,re,json
sys.path.insert(0,os.path.expanduser('~/株分析/AI予想')); src=open(os.path.expanduser('~/株分析/AI予想/aip_fetch_ext.py')).read()
B=os.path.expanduser('~/米国株分析/'); con=open(B+'sentiment/sec_contact.txt').read().strip(); ua={'User-Agent':f'us-charts personal research {con}'}
o=pd.read_csv('us_issues.csv',keep_default_na=False,na_values=['']); o=o[o.区分.str.startswith(('年次_直近','四半期_直近','年次_過去'))]; o=o[o.区分.eq('年次_直近')|o.区分.eq('四半期_直近')|(o.区分.eq('年次_過去')&o.項目.isin(['売上高','当期純利益','総資産','自己資本']))]
o=o[o.区分=='年次_直近']
norm=lambda s: s.upper().replace('.','').replace('-','')
cik={norm(x['ticker']):x['cik_str'] for x in requests.get('https://www.sec.gov/files/company_tickers.json',headers=ua,timeout=60).json().values()}

import re as _re
from concurrent.futures import ThreadPoolExecutor
from datetime import date
D=lambda s: date.fromisoformat(s).toordinal()
KEY={'売上高':'Revenue|Sales','営業利益':'OperatingIncome','当期純利益':'NetIncome|ProfitLoss','総資産':'^Assets$','自己資本':'StockholdersEquity|PartnersCapital|MembersEquity'}
def work(c):
    k=cik.get(norm(c)); g=o[o.コード==c]; out=[]
    if not k: return [dict(コード=c,判定='SECに番号なし')]
    try: r=requests.get(f'https://data.sec.gov/api/xbrl/companyfacts/CIK{k:010d}.json',headers=ua,timeout=60); time.sleep(.4)
    except Exception as e: return [dict(コード=c,判定='取得失敗')]
    if r.status_code!=200: return [dict(コード=c,判定=f'取得失敗{r.status_code}')]
    F=[(tag,x.get('start',''),x['end'],x['val']) for tx in r.json()['facts'].values() for tag,v in tx.items() for u,L in v['units'].items() if u.startswith('USD') and '/' not in u for x in L if x['end']>='2021-06']
    for _,w in g.iterrows():
        a=float(w.サイト); end=D(w.備考[:10]); inst=w.項目 in('総資産','自己資本'); yr=w.区分.startswith('年次'); tol=max(abs(a)*.0015,1000); same=other=None
        for t,s0,e,v in F:
            if abs(v-a)>tol: continue
            n=D(e)-D(s0) if s0 else 0
            if abs(D(e)-end)<=10 and (inst or (350<=n<=380 if yr else 80<=n<=100)): same=t; break
            if (inst or n>=80) and _re.search(KEY[w.項目],t): other=f'{t} {s0}〜{e}'
        v='同じ期間の別の項目と一致' if same else ('別の期間の値と一致' if other else '一致する値なし')
        out.append(dict(コード=c,銘柄名=w.銘柄名,区分=w.区分,項目=w.項目,期末=w.備考[:10],サイト=a,SEC=w.照合先,比=w.比,判定=v,SECの項目=same or other or '',時価総額=w.時価総額))
    return out
cs=o.sort_values('時価総額',ascending=False).コード.drop_duplicates().tolist(); res=[]; t0=time.time()
with ThreadPoolExecutor(4) as ex:
    for i,q in enumerate(ex.map(work,cs)):
        res+=q
        if i%100==0: pd.DataFrame(res).to_csv('us_sec_class.csv',index=False,encoding='utf-8-sig'); print(i,round(time.time()-t0),flush=True)
pd.DataFrame(res).to_csv('us_sec_class.csv',index=False,encoding='utf-8-sig'); print('END',len(res),round(time.time()-t0))
