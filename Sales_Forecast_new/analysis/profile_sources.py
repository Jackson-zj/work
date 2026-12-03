"""Read-only exploration of source workbooks, before model design approval."""
from pathlib import Path
import importlib.util
import json
import warnings
import numpy as np
import pandas as pd

warnings.filterwarnings('ignore', message='Workbook contains no default style')
root = Path(__file__).resolve().parents[1]
frames = []
cache = root / 'analysis' / 'source_profile_cache.parquet'
report = {'libraries': {n: importlib.util.find_spec(n) is not None for n in
                       ['sklearn', 'lightgbm', 'catboost', 'xgboost', 'pyarrow']}, 'files': []}
for path in sorted((root / 'data').glob('*.xlsx')):
    if path.name.startswith('~$'):
        continue
    book = pd.ExcelFile(path)
    sheet_info = []
    for sheet in book.sheet_names:
        data = pd.read_excel(book, sheet_name=sheet)
        sheet_info.append({'sheet': sheet, 'rows': len(data), 'columns': list(data.columns)})
        if 'ASIN' in data and '日期' in data:
            data['_source_file'] = path.name
            frames.append(data)
    report['files'].append({'file': path.name, 'sheets': sheet_info})
    print('READ', path.name, [(s['sheet'], s['rows']) for s in sheet_info], flush=True)
    book.close()

d = pd.concat(frames, ignore_index=True)
cache.parent.mkdir(parents=True, exist_ok=True)
d.astype({c:'string' for c in d.select_dtypes(include='object').columns}).to_parquet(cache,index=False)
print('COLUMNS',list(d.columns),flush=True)
print('DATE_EXAMPLES',d.groupby('_source_file')['日期'].first().to_dict(),flush=True)
d['month'] = pd.to_datetime(d['日期'].astype(str).str[:10], errors='coerce')
d['days'] = d.month.dt.days_in_month
d['site'] = d['店铺/站点'].astype(str).str.rsplit(':', n=1).str[-1]
numeric = ['销量','订单量','Sessions-Total','CVR','BuyBox','平均销售价格','售价',
           '星级/评分','评论数','差评数','广告曝光量','广告点击量','广告订单量',
           '广告花费','广告销售额','自然订单量','大类排名','小类排名']
for c in numeric:
    if c in d:
        d[c] = pd.to_numeric(d[c], errors='coerce')
valid = d[d.ASIN.notna() & d.ASIN.ne('-')].copy()
key = ['店铺/站点','ASIN']
fullkey = key+['MSKU']
report['summary'] = {'rows':len(d), 'columns':len(d.columns)-4,
    'start':str(d.month.min().date()), 'end':str(d.month.max().date()),
    'months':int(d.month.nunique()), 'invalid_dates':int(d.month.isna().sum()),
    'invalid_asin_rows':int(len(d)-len(valid)),
    'invalid_asin_units':float(d.loc[~d.index.isin(valid.index),'销量'].sum()),
    'valid_shop_asin_combinations':int(valid.groupby(key).ngroups),
    'valid_fullkey_combinations':int(valid.groupby(fullkey).ngroups),
    'valid_asins':int(valid.ASIN.nunique()), 'sites':sorted(valid.site.unique()),
    'duplicate_shop_asin_month_extra_rows':int(valid.duplicated(['month']+key).sum()),
    'duplicate_fullkey_month_extra_rows':int(valid.duplicated(['month']+fullkey).sum()),
    'traffic_missing':int(valid['Sessions-Total'].isna().sum()),
    'traffic_missing_positive_units':int((valid['Sessions-Total'].isna() & valid['销量'].gt(0)).sum()),
    'traffic_zero_positive_units':int((valid['Sessions-Total'].eq(0) & valid['销量'].gt(0)).sum()),
    'cvr_above_one':int(valid.CVR.gt(1).sum()),
    'negative_units':int(valid['销量'].lt(0).sum())}
mask=valid['Sessions-Total'].gt(0)&valid.CVR.notna()
report['summary']['unit_cvr_match_fraction']=float(((valid.loc[mask,'销量']/valid.loc[mask,'Sessions-Total']-valid.loc[mask,'CVR']).abs()<=.000051).mean())
report['monthly']=[]
for month,g in valid.groupby('month'):
    ok=g['Sessions-Total'].gt(0)
    report['monthly'].append({'month':str(month.date()),'rows':len(g),
        'units':float(g['销量'].sum()),'sessions':float(g['Sessions-Total'].sum()),
        'unit_cvr':float(g.loc[ok,'销量'].sum()/g.loc[ok,'Sessions-Total'].sum()) if g.loc[ok,'Sessions-Total'].sum()>0 else None,
        'missing_sessions':int(g['Sessions-Total'].isna().sum())})
report['history_months_distribution']={str(k):int(v) for k,v in valid.groupby(key).month.nunique().value_counts().sort_index().items()}
# Diagnose adjacent calendar months, not adjacent observations across gaps.
a=valid.sort_values(key+['month']).drop_duplicates(key+['month']).copy()
a['ordinal']=a.month.dt.year*12+a.month.dt.month
gr=a.groupby(key)
a['previous_ordinal']=gr.ordinal.shift()
for name,col in [('traffic','Sessions-Total'),('sales','销量')]:
    a[name+'_daily']=a[col]/a.days
    a['previous_'+name]=a.groupby(key)[name+'_daily'].shift()
a['unit_rate']=a['销量']/a['Sessions-Total'].where(a['Sessions-Total'].gt(0))
a['previous_rate']=a.groupby(key).unit_rate.shift()
pairs=a[a.ordinal.sub(a.previous_ordinal).eq(1)]
report['stability']={'consecutive_pairs':len(pairs),'note':'Diagnostics only; positive denominators. CVR subset requires current and previous sessions >=100.'}
for name,col,prev in [('traffic','traffic_daily','previous_traffic'),('sales','sales_daily','previous_sales'),('unit_cvr','unit_rate','previous_rate')]:
    ok=pairs[col].notna()&pairs[prev].gt(0)
    if name=='unit_cvr':
        previous_sessions=a.groupby(key)['Sessions-Total'].shift()
        ok &= pairs['Sessions-Total'].ge(100)&previous_sessions.loc[pairs.index].ge(100)
    changes=(pairs.loc[ok,col]/pairs.loc[ok,prev]-1).abs()
    report['stability'][name]={'pairs':len(changes),'median_abs_month_change':float(changes.median()),
        'p75_abs_month_change':float(changes.quantile(.75)), 'within_20pct':float(changes.le(.2).mean())}
# Snapshot-risk flags: historical constancy alone cannot establish availability.
report['metadata']=[]
for col in ['售价','品类','销售负责人','商品运营状态','星级/评分','评论数']:
    counts=valid.groupby(key)[col].nunique(dropna=True)
    report['metadata'].append({'column':col,'multi_value_series':int(counts.gt(1).sum()),'total_series':int(len(counts))})
out=root/'analysis'/'source_profile_2026-11-16.json'
out.write_text(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
print(json.dumps({k:v for k,v in report.items() if k!='files'},ensure_ascii=False,indent=2),flush=True)
