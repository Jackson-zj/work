"""Enrich frozen 15-month predictions and summarize units and local-currency revenue."""
from pathlib import Path
import json
import numpy as np
import pandas as pd
K=['asin','自定义sku','站点']
P=Path('outputs/recursive_forecast_15m_model20261103_origin202609')
S=Path('outputs/sales_training_202401_202609')
O=Path('forecast/截止9月模型/类目站点销售汇总')
O.mkdir(parents=True,exist_ok=True)
def read(p):
 try:return pd.read_csv(p,dtype={k:str for k in K})
 except UnicodeDecodeError:return pd.read_csv(p,dtype={k:str for k in K},encoding='gb18030')
def save(d,n):d.to_csv(O/n,index=False,encoding='utf-8-sig')
f=read(P/'predictions.csv'); original=f.copy()
m=read(S/'monthly_merged.csv');m=m[m['年月']<='2026-09']
s=read(S/'source_mapping.csv')
# Prefer the modal source category, with a deterministic tie break.
s['原类目']=s['原类目'].fillna('').str.strip()
s=s[s['原类目'].ne('')]
c=s.groupby(K+['原类目']).size().rename('n').reset_index().sort_values(['n','原类目'],ascending=[False,True]).drop_duplicates(K)
c=c[K+['原类目']].rename(columns={'原类目':'源数据类目'})
f=f.merge(c,on=K,how='left',validate='many_to_one',sort=False)
f['原预测类目']=f['类目'];f['SKU前缀']=f['自定义sku'].str.extract(r'^([A-Za-z]+)',expand=False).str.upper().fillna('无字母前缀')
f['类目来源']=np.where(f['源数据类目'].notna(),'源数据','SKU前缀')
f['类目']=f['源数据类目'].fillna('前缀-'+f['SKU前缀'])
# Use the latest observed positive realized monthly unit price, within the product and currency.
v=m[m['销量'].gt(0)&m['销售额'].gt(0)].copy();v['计价单价']=v['销售额']/v['销量']
v=v[np.isfinite(v['计价单价'])].sort_values('年月').drop_duplicates(K+['币种'],keep='last')
v=v[K+['币种','年月','计价单价']].rename(columns={'年月':'单价来源月份'})
f=f.merge(v,on=K+['币种'],how='left',validate='many_to_one',sort=False)
f['国家']=f['站点'].map({'US':'美国','UK':'英国','DE':'德国'})
f['预测销售额']=f['预测月销量']*f['计价单价']
f['未计价预测销量']=f['预测月销量'].where(f['计价单价'].isna(),0)
f['已计价预测销量']=f['预测月销量'].where(f['计价单价'].notna(),0)
f['未计价产品']=f['计价单价'].isna().astype(int)
assert len(f)==len(original)==183900 and f['目标年月'].nunique()==15
assert not f.duplicated(K+['目标年月']).any()
assert np.allclose(f['预测月销量'],original['预测月销量'],rtol=0,atol=0)
assert f['类目'].notna().all()
def aggregate(keys, data=None):
 f=data if data is not None else globals()["f"]
 g=f.groupby(keys,dropna=False)
 out=g.agg(预测销量=('预测月销量','sum'),已计价预测销量=('已计价预测销量','sum'),未计价预测销量=('未计价预测销量','sum')).reset_index()
 amount=g['预测销售额'].sum(min_count=1).reset_index()
 out=out.merge(amount,on=keys,validate='one_to_one')
 counts=f.drop_duplicates(keys+K if '站点' not in keys else keys+['asin','自定义sku']).groupby(keys,dropna=False).agg(产品数=('asin','size'),未计价产品数=('未计价产品','sum')).reset_index()
 out=out.merge(counts,on=keys,validate='one_to_one')
 out['销售额覆盖销量比例']=out['已计价预测销量']/out['预测销量']
 assert np.isclose(out['预测销量'].sum(),f['预测月销量'].sum())
 assert np.isclose(out['预测销售额'].sum(),f['预测销售额'].sum())
 return out
keys=['类目','站点','国家','币种']
total=aggregate(keys); monthly=aggregate(keys+['目标年月']); sites=aggregate(['站点','国家','币种'])
save(f,'预测15个月_含类目销售额明细.csv');save(total,'类目站点_15个月合计.csv');save(monthly,'类目站点_逐月汇总.csv');save(sites,'站点_15个月合计.csv')
meta=f.drop_duplicates(K)[K+['类目','类目来源','SKU前缀','国家','币种','计价单价','单价来源月份']]
for base in [Path('forecast/截止9月模型'),P]:
 for name in ['product_15m_summary.csv','product_2027_summary.csv']:
  p=base/name
  if p.exists():
   d=read(p); cols=[x for x in meta.columns if x not in K];d=d.drop(columns=[x for x in cols if x in d.columns]);d=d.merge(meta,on=K,how='left',validate='one_to_one',sort=False)
   d.to_csv(p.with_name(p.stem+'_含类目.csv'),index=False,encoding='utf-8-sig')
for label,value in [('预测月销量','销量'),('预测销售额','销售额')]:
 w=f.pivot(index=K+['类目','国家','币种'],columns='目标年月',values=label);w['15个月合计']=w.sum(axis=1,min_count=1);save(w.reset_index(),f'产品15个月_{value}.csv')

annual=f[f['目标年月'].str.startswith('2027-')].copy()
assert sorted(annual['目标年月'].unique())==[f'2027-{m:02d}' for m in range(1,13)]
assert len(annual)==12260*12
annual_total=aggregate(keys,annual);annual_sites=aggregate(['站点','国家','币种'],annual)
save(annual_total,'类目站点_2027年12个月合计.csv');save(annual_sites,'站点_2027年12个月合计.csv')
for filename,groups in [('类目站点_15个月合计.csv',keys),('站点_15个月合计.csv',['站点','国家','币种'])]:
 existing=read(O/filename)
 extra=aggregate(groups,annual)[groups+['预测销量','预测销售额','未计价预测销量']].rename(columns={'预测销量':'2027年12个月预测销量合计','预测销售额':'2027年12个月预测销售额合计','未计价预测销量':'2027年12个月未计价预测销量'})
 existing.merge(extra,on=groups,validate='one_to_one').to_csv(O/filename,index=False,encoding='utf-8-sig')
for label,value in [('预测月销量','销量'),('预测销售额','销售额')]:
 w=annual.pivot(index=K+['类目','国家','币种'],columns='目标年月',values=label);w['2027年12个月合计']=w.sum(axis=1,min_count=1);save(w.reset_index(),f'产品2027年12个月_{value}.csv')
 d=read(O/f'产品15个月_{value}.csv');months=[f'2027-{m:02d}' for m in range(1,13)];d['2027年12个月合计']=d[months].sum(axis=1,min_count=1);save(d,f'产品15个月_{value}.csv')
print('2027 annual totals');print(annual_sites.to_string(index=False))

save(meta[meta['计价单价'].isna()],'缺少单价产品.csv')
checks={'products':len(meta),'rows':len(f),'months':sorted(f['目标年月'].unique().tolist()),'prefix_fallback_products':int(meta['类目来源'].eq('SKU前缀').sum()),'unpriced_products':int(meta['计价单价'].isna().sum()),'unpriced_forecast_units':float(f['未计价预测销量'].sum()),'forecast_units_unchanged':True,'summary_totals_reconciled':True}
(O/'verification.json').write_text(json.dumps(checks,ensure_ascii=False,indent=2),encoding='utf-8')
(O/'统计口径.md').write_text('期间：2026-10至2027-12。\n类目：使用源工作簿提取的source_mapping.csv，按asin+自定义sku+站点匹配；多类目取众数，同票按类目名称排序。缺失时取SKU开头连续英文字母。\n销售额：预测销量×同产品同站点同币种截至2026-09最近一个销量和销售额均为正的月份成交均价（销售额/销量），15个月固定。单价月份见明细；未扣退货、广告等费用。\n缺少单价的销售额留空，汇总金额仅包含可计价部分；未计价销量和产品数单列，不能将其视作0销售额。\n币种按源数据保留，各币种不直接相加；未作汇率换算。DE沿用模型站点，历史处理将欧洲其他国家归入DE。\n原预测销量不变；本次只补充元数据和销售额估算。\n',encoding='utf-8')
print(json.dumps(checks,ensure_ascii=False));print(sites.to_string(index=False))
