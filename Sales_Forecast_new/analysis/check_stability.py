"""Comparable descriptive stability slices; no training or feature dataset."""
from pathlib import Path
import json
import numpy as np
import pandas as pd

root=Path(__file__).resolve().parents[1]
d=pd.read_parquet(root/'analysis/source_profile_cache.parquet')
d=d[d.ASIN.notna()&d.ASIN.ne('-')].copy()
d['month']=pd.to_datetime(d['日期'].str[:10])
d['ordinal']=d.month.dt.year*12+d.month.dt.month
d['days']=d.month.dt.days_in_month
for c in ['Sessions-Total','销量']:
    d[c]=pd.to_numeric(d[c],errors='coerce')
d=d.sort_values(['店铺/站点','ASIN','month'])
d['traffic']=d['Sessions-Total']/d.days
d['sales']=d['销量']/d.days
d['rate']=d['销量']/d['Sessions-Total'].where(d['Sessions-Total'].gt(0))
key=['店铺/站点','ASIN']
for col in ['ordinal','Sessions-Total','traffic','sales','rate']:
    d['prev_'+col]=d.groupby(key)[col].shift()
d['history_count']=d.groupby(key).cumcount()
base=d.ordinal.sub(d.prev_ordinal).eq(1)&d['Sessions-Total'].ge(100)&d['prev_Sessions-Total'].ge(100)&d.prev_sales.gt(0)
out={}
for label,mask in [('all_common',base),('2026_common',base&d.month.ge('2026-01-01')),('2026_mature',base&d.month.ge('2026-01-01')&d.history_count.ge(12)),('2026_high_traffic',base&d.month.ge('2026-01-01')&d['Sessions-Total'].ge(1000)&d['prev_Sessions-Total'].ge(1000))]:
    x=d.loc[mask]
    out[label]={'pairs':len(x)}
    for col in ['traffic','sales','rate']:
        change=(x[col]/x['prev_'+col]-1).abs()
        out[label][col]={'median_absolute_relative_change':float(change.median()),'within_20pct_fraction':float(change.le(.2).mean())}
p=root/'analysis/stability_comparison_2026-11-16.json'
p.write_text(json.dumps(out,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
print(json.dumps(out,ensure_ascii=False,indent=2))
