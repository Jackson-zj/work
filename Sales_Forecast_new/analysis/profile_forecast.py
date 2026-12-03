"""Read-only source profiling and rolling-origin exploratory backtest."""
from pathlib import Path
import calendar
import json
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
source = next((ROOT / 'data').glob('*.xlsx'))
raw = pd.read_excel(source)
d = raw.copy()
d['month'] = pd.to_datetime(d['日期'].str[:10])
d['days'] = d['month'].dt.days_in_month
d['site'] = d['店铺/站点'].str.rsplit(':', n=1).str[-1]
for c in ['销量', '订单量', 'Sessions-Total', 'CVR', 'BuyBox', '广告订单量', '自然订单量', '广告点击量']:
    d[c] = pd.to_numeric(d[c], errors='coerce')
key = ['店铺/站点', 'ASIN', 'MSKU']
valid = d[d.ASIN.ne('-')].copy()
stats = {
    'source': str(source), 'rows': len(d), 'columns': len(raw.columns),
    'sites': d.site.value_counts().to_dict(),
    'invalid_asin_rows': int(d.ASIN.eq('-').sum()),
    'invalid_asin_units': int(d.loc[d.ASIN.eq('-'), '销量'].sum()),
    'traffic_missing': int(d['Sessions-Total'].isna().sum()),
    'traffic_missing_positive_units': int((d['Sessions-Total'].isna() & d['销量'].gt(0)).sum()),
    'zero_traffic_positive_units': int((d['Sessions-Total'].eq(0) & d['销量'].gt(0)).sum()),
    'cvr_over_one': int(d.CVR.gt(1).sum()),
    'natural_negative': int(d['自然订单量'].lt(0).sum()),
    'order_equals_ad_plus_natural': int((d['订单量'].sub(d['广告订单量']).sub(d['自然订单量']).abs() < .001).sum()),
    'duplicate_month_shop_asin_rows': int(d.duplicated(['month', '店铺/站点', 'ASIN'], keep=False).sum()),
    'duplicate_month_full_key': int(d.duplicated(['month'] + key).sum()),
}
stats['monthly'] = []
for month, g in d.groupby('month'):
    traffic = g['Sessions-Total'].sum()
    covered = g['Sessions-Total'].gt(0)
    stats['monthly'].append({'month': str(month.date()), 'rows': len(g),
        'units': int(g['销量'].sum()), 'sessions': int(traffic),
        'covered_units': int(g.loc[covered,'销量'].sum()),
        'weighted_unit_rate': float(g.loc[covered,'销量'].sum()/traffic)})
history_counts = valid.groupby(key)['month'].nunique().value_counts().sort_index()
stats['months_per_listing'] = {str(k): int(v) for k,v in history_counts.items()}
stats['backtest'] = []
for target in sorted(valid.month.unique())[2:]:
    target = pd.Timestamp(target)
    train = valid[valid.month.lt(target)].copy()
    train['age'] = (target.year-train.month.dt.year)*12+target.month-train.month.dt.month
    train = train[train.age.le(3)]
    train['w'] = 4-train.age
    # Per-site prior uses only training rows with usable sessions.
    t = train[train['Sessions-Total'].gt(0)]
    priors = t.groupby('site').apply(lambda g: g['销量'].sum()/g['Sessions-Total'].sum(), include_groups=False).to_dict()
    hist = {k:g.sort_values('month') for k,g in train.groupby(key)}
    results = []
    current = valid[valid.month.eq(target)]
    for _, row in current.iterrows():
        g = hist.get(tuple(row[k] for k in key))
        if g is None or g.iloc[-1]['age'] != 1:
            continue
        last = g.iloc[-1]
        last_sales = last['销量']/last.days*row.days
        average_sales = (g['销量']/g.days*g.w).sum()/g.w.sum()*row.days
        usable = g[g['Sessions-Total'].gt(0)]
        split = trend = last_sales
        if last['Sessions-Total'] > 0 and len(usable):
            prior = priors.get(row.site, 0)
            rate = ((usable['销量']*usable.w).sum()+300*prior)/((usable['Sessions-Total']*usable.w).sum()+300)
            flow = last['Sessions-Total']/last.days*row.days
            split = flow*rate
            growth = 1.
            if len(g) >= 2:
                previous = g.iloc[-2]
                if previous['age'] == 2 and previous['Sessions-Total'] > 0:
                    ratio = (last['Sessions-Total']/last.days)/(previous['Sessions-Total']/previous.days)
                    growth = np.clip(ratio,.7,1.3)**.5
            trend = split*growth
        results.append([row['销量'], last_sales, average_sales, split, trend])
    a = np.asarray(results)
    actual = a[:,0]
    metrics = {}
    for i,name in enumerate(['last_daily_sales','weighted_daily_sales','traffic_shrunk_cvr','traffic_trend_shrunk_cvr'],1):
        pred=a[:,i]
        metrics[name]={'wape':float(abs(pred-actual).sum()/actual.sum()),
                       'bias':float((pred-actual).sum()/actual.sum()),
                       'mae':float(abs(pred-actual).mean())}
    stats['backtest'].append({'target':str(target.date()), 'evaluated_rows':len(a),
        'total_target_rows':len(current), 'actual_units':float(actual.sum()),
        'unit_coverage':float(actual.sum()/current['销量'].sum()), 'metrics':metrics})

out = ROOT/'analysis'/'profile_results.json'
out.write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding='utf-8')
print(json.dumps(stats, ensure_ascii=False, indent=2))
