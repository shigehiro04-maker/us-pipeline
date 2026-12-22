import pandas as pd
d=pd.read_csv('us_sec_class.csv',keep_default_na=False,na_values=['']); print(d.groupby(['区分','項目','判定']).size().unstack(fill_value=0).to_string()); print(d[d.区分.isna()].判定.value_counts())
for i in ['当期純利益','売上高','営業利益','自己資本','総資産']:
    for v in ['別の期間の値と一致','一致する値なし']:
      z=d[(d.項目==i)&(d.判定==v)].sort_values('時価総額',ascending=False); print('\n##',i,v,len(z)); print(z.head(22)[['コード','銘柄名','期末','サイト','SEC','比','SECの項目']].to_string(index=False,max_colwidth=60))
