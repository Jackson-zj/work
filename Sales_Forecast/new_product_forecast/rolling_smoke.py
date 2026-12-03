"""Disposable integration check: exercise a 2027 rolling cutoff with an actually launched product."""
from pathlib import Path
import argparse
import json
import subprocess
import sys
import tempfile
import pandas as pd
from .pipeline import run

root=Path('.');folder=Path(tempfile.mkdtemp(prefix='new_product_rolling_smoke_',dir='outputs'))
p=pd.read_pickle('outputs/new_product_forecast_cache/products.pkl');m=pd.read_pickle('outputs/new_product_forecast_cache/monthly.pkl')
r=p.iloc[0].copy();r['asin']='ZZROLL0001';r['自定义sku']='ZZROLLSKU';r['站点']='US';r['币种']='USD';r['类目']='TY-玩具';r['统一编号']='ZZROLLSTYLE';r['上架日期']=pd.Timestamp('2027-01-01');r['开发日期']=pd.Timestamp('2026-10-01')
p=pd.concat([p,pd.DataFrame([r])],ignore_index=True);p.to_csv(folder/'products.csv',index=False,encoding='utf-8-sig')
extra=pd.DataFrame([{'asin':'ZZROLL0001','自定义sku':'ZZROLLSKU','站点':'US','年月':'2027-01','销量':0.,'销售额':0.,'销量缺失来源行数':0},{'asin':'ZZROLL0001','自定义sku':'ZZROLLSKU','站点':'US','年月':'2027-02','销量':10.,'销售额':100.,'销量缺失来源行数':0}]);m=pd.concat([m,extra],ignore_index=True);m.to_csv(folder/'monthly.csv',index=False,encoding='utf-8-sig')
args=argparse.Namespace(root='.',output=str(folder/'version'),products=str(folder/'products.csv'),monthly=str(folder/'monthly.csv'),existing_forecast=None,previous='forecast/新品滚动预测/2026-11-17_v4',launch_through='2027-02',sales_through='2027-02',year=2027,run_date='2027-03-17')
run(args)
k=pd.read_csv(folder/'version/已知产品月度预测.csv');k=k[k['asin']=='ZZROLL0001']
assert k.loc[k['目标年月']=='2027-01','预测销量'].iloc[0]==0
assert k.loc[k['目标年月']=='2027-02','预测销量'].iloc[0]==10
assert k.loc[k['目标年月']=='2027-01','销量值来源'].iloc[0]=='实际'
assert k.loc[k['目标年月']=='2027-04','生命周期'].iloc[0]=='成熟产品'
c=pd.read_csv(folder/'version/2027上新批次销售额.csv')
assert len(c[(c['类目']=='TY-玩具')&(c['上架月']=='2027-01')])>0
q=pd.read_csv(folder/'version/预计上新批次月度贡献.csv');assert q['上架月'].min()=='2027-03'
plan=pd.read_csv(folder/'version/上新计划.csv');observed=plan[(plan['类目']=='TY-玩具')&(plan['上架月']=='2027-01')];assert observed['建议上线款数'].iloc[0]==1
assert observed['计划状态'].iloc[0]=='实际已上新'
try:run(args)
except FileExistsError:pass
else:raise AssertionError('Existing version was overwritten')
(folder/'passed.json').write_text(json.dumps({'actual_zero_replaces_prediction':True,'observed_target_year_cohorts_preserved':True,'new_to_mature_transition':True,'past_synthetic_cohorts_removed':True,'observed_launch_counts_preserved':True,'immutable_versions':True},indent=2),encoding='utf-8')
print('ROLLING INTEGRATION PASSED',flush=True)
