"""Compare frozen old ensemble with fixed-flow experiment, no retraining."""
from pathlib import Path
import json
import numpy as np
import pandas as pd

root=Path(__file__).resolve().parents[1]
old_path=Path('D:/workspace/Sales_Forecast/outputs/lightgbm_xgboost_ensemble_1_3_20261103/comparison_predictions.csv')
old=pd.read_csv(old_path,dtype={'asin':str,'自定义sku':str,'站点':str}).rename(columns={
    '自定义sku':'sku','站点':'site','预测距离':'horizon','目标月销量':'old_actual'})
old['origin']=pd.to_datetime(old['origin'])
old['target_month']=[o+pd.DateOffset(months=int(h)) for o,h in zip(old.origin,old.horizon)]
new=pd.read_parquet(root/'outputs/eu_fixed_flow_h123_20261116/test_predictions.parquet')
new=new[new.origin.eq('2026-05-01')].copy()
keys=['asin','sku','site','origin','horizon']
matched=old[keys+['target_month','old_actual','ensemble_prediction']].merge(
    new[keys+['target','y_units','selected_fixed','direct']],on=keys,how='inner',validate='one_to_one')
assert matched.target.eq(matched.target_month).all()
known=matched.old_actual.notna()&matched.y_units.notna()
matched['actual_equal']=known&np.isclose(matched.old_actual,matched.y_units,rtol=0,atol=1e-8)
same=matched[matched.actual_equal].copy()

def score(a,p):
    mask=a.notna();a=a[mask];p=p[mask];e=p-a
    return {'n':int(len(a)),'actual_units':float(a.sum()),'predicted_units':float(p.sum()),
        'wape':float(e.abs().sum()/a.sum()) if a.sum() else None,
        'bias':float(e.sum()/a.sum()) if a.sum() else None}

result={'old_source':str(old_path),'origin':'2026-05','scope':'h=1/2/3 targets June/July/August 2026; frozen historical predictions, not new blind test',
        'original_pool':[],'equal_actual_pool':[],'alignment':[]}
for h in [1,2,3]:
    a=old[old.horizon.eq(h)];b=new[new.horizon.eq(h)]
    result['original_pool'].append({'horizon':h,'old_ensemble':score(a.old_actual,a.ensemble_prediction),
        'new_fixed_flow':score(b.y_units,b.selected_fixed),'new_direct':score(b.y_units,b.direct)})
    m=matched[matched.horizon.eq(h)];s=same[same.horizon.eq(h)]
    result['alignment'].append({'horizon':h,'matched_keys':len(m),'both_actual_known':int((m.old_actual.notna()&m.y_units.notna()).sum()),
        'equal_actual_keys':len(s),'different_known_actual_keys':int((m.old_actual.notna()&m.y_units.notna()&~m.actual_equal).sum()),
        'equal_actual_units':float(s.y_units.sum()),'fraction_of_new_original_units':float(s.y_units.sum()/b.y_units.sum())})
    result['equal_actual_pool'].append({'horizon':h,'old_ensemble':score(s.y_units,s.ensemble_prediction),
        'new_fixed_flow':score(s.y_units,s.selected_fixed),'new_direct':score(s.y_units,s.direct)})
same.to_csv(root/'analysis/legacy_fixed_flow_equal_actual.csv',index=False,encoding='utf-8-sig')
(root/'analysis/legacy_fixed_flow_comparison.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(result,ensure_ascii=False,indent=2))
