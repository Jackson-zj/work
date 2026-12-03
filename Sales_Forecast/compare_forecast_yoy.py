"""Compare 2027 forecast with available 2026 actuals on matched product-months."""
from pathlib import Path
import pandas as pd
import numpy as np
import json
O=Path('forecast/截止9月模型/类目站点销售汇总')
K=['asin','自定义sku','站点']
f=pd.read_csv(O/'预测15个月_含类目销售额明细.csv',dtype={k:str for k in K})
f=f[f['目标年月'].str.startswith('2027-')].copy(); f['同期年月']='2026-'+f['目标年月'].str[-2:]
m=pd.read_csv('outputs/sales_training_202401_202609/monthly_merged.csv',dtype={k:str for k in K})
a=m[K+['币种','年月','销量','销售额']].rename(columns={'年月':'同期年月','销量':'2026实际销量','销售额':'2026实际销售额'})
d=f.merge(a,on=K+['币种','同期年月'],how='left',validate='one_to_one')
d['销量可比']=d['2026实际销量'].notna()
d['销售额可比']=d['2026实际销售额'].notna()&d['预测销售额'].notna()
for name,col,mask in [('2026同期销量','2026实际销量','销量可比'),('2027预测销量_可比','预测月销量','销量可比'),('2026同期销售额','2026实际销售额','销售额可比'),('2027预测销售额_可比','预测销售额','销售额可比')]:
 d[name]=d[col].where(d[mask])
d['2026销量缺失产品月']=~d['销量可比'];d['2026销售额缺失产品月']=d['2026实际销售额'].isna();d['预测销售额缺失产品月']=d['预测销售额'].isna()
metrics=['2026同期销量','2027预测销量_可比','2026同期销售额','2027预测销售额_可比']
def agg(data,keys):
 g=data.groupby(keys,dropna=False)
 r=g[metrics].sum(min_count=1).reset_index()
 counts=g.agg(产品月数=('asin','size'),销量可比产品月数=('销量可比','sum'),销售额可比产品月数=('销售额可比','sum'),实际销量缺失产品月数=('2026销量缺失产品月','sum'),实际销售额缺失产品月数=('2026销售额缺失产品月','sum'),预测销售额缺失产品月数=('预测销售额缺失产品月','sum')).reset_index()
 r=r.merge(counts,on=keys,validate='one_to_one')
 for kind in ['销量','销售额']:
  actual=r['2026同期'+kind];pred=r['2027预测'+kind+'_可比'];r[kind+'增减']=pred-actual;r[kind+'同比增长率']=(pred/actual-1).where(actual.ne(0)&actual.notna())
 assert np.isclose(r['2027预测销量_可比'].sum(),data['2027预测销量_可比'].sum())
 assert np.isclose(r['2026同期销量'].sum(),data['2026同期销量'].sum())
 assert np.isclose(r['2027预测销售额_可比'].sum(),data['2027预测销售额_可比'].sum())
 return r
keys=['类目','站点','国家','币种'];sites=['站点','国家','币种']
def save(data,name):data.to_csv(O/name,index=False,encoding='utf-8-sig')
for end,label in [(8,'1至8月'),(9,'1至9月')]:
 part=d[d['目标年月'].str[-2:].astype(int)<=end]
 assert len(part)==12260*end
 save(agg(part,keys),f'类目站点_2027对2026同期_{label}.csv');s=agg(part,sites);save(s,f'站点_2027对2026同期_{label}.csv')
 if end==8:print(s.to_string(index=False))
save(agg(d,keys+['目标年月','同期年月']),'类目站点_2027对2026同期_逐月.csv')
save(agg(d,sites+['目标年月','同期年月']),'站点_2027对2026同期_逐月.csv')
save(d[K+['类目','国家','币种','目标年月','同期年月','预测月销量','预测销售额','2026实际销量','2026实际销售额','销量可比','销售额可比']],'产品_2027对2026同期_明细.csv')
(O/'同比统计口径.md').write_text('比较：2027年预测对2026年相同月份实际。主区间为1—8月，另列1—9月。2026年实际仅截至9月，且9月销量只有2459/12260个产品有效，故1—9月结果不宜作为完整同比。10—12月实际未知，同比留空。\n销量可比条件：同ASIN+SKU+站点+币种、同月份，2026实际销量非空。销售额可比条件：2026实际销售额和2027预测销售额均非空。两项指标的可比产品集合可能不同；缺失不按零处理。实际金额保留原值，包括0或负数；同比基数为0时增长率留空。\n同比=(预测-实际)/实际。CSV增长率以小数存储，例如0.1代表10%。各币种分别统计。预测金额沿用最近有效历史成交均价；不能视为独立售价预测。DE沿用原模型欧洲站点归并规则。\n统计范围为现有12260个预测产品，不含先前源数据清洗排除的记录。\n',encoding='utf-8')
print('Verified paired totals; 12260 products, 12 forecast months; unavailable actuals remain blank.')
