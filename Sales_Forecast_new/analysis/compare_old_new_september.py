"""Read-only historical comparison; never changes models or selection."""
from pathlib import Path
import json
import numpy as np
import pandas as pd

root=Path(__file__).resolve().parents[1]
old=pd.read_csv(Path('D:/workspace/Sales_Forecast/outputs/september_update_20261103/september_errors.csv'),
                dtype={'asin':str,'自定义sku':str,'站点':str})
new=pd.read_parquet(root/'outputs/traffic_cvr_h123_20261116/test_predictions.parquet')
new=new[new.horizon.eq(1)&new.origin.eq(pd.Timestamp('2026-08-01'))&new.y_units.notna()].copy()
keys=['asin','sku','site']
methods=['direct_selected','split_pure','baseline_split','baseline_last']
agg=new.groupby(keys,dropna=False)[['y_units']+methods].sum().reset_index()
old=old.rename(columns={'自定义sku':'sku','站点':'site','销量':'old_actual','预测月销量':'old_prediction'})
if old.duplicated(keys).any():raise ValueError('Old keys not unique')
matched=old.merge(agg,on=keys,how='inner',validate='one_to_one')
matched['actual_equal']=np.isclose(matched.old_actual,matched.y_units,rtol=0,atol=.001)
same=matched[matched.actual_equal].copy()
def metrics(a,p):
    e=p-a
    return {'n':len(a),'actual':float(a.sum()),'predicted':float(p.sum()),
        'wape':float(abs(e).sum()/a.sum()),'bias':float(e.sum()/a.sum())}
report={'scope':'origin 2026-08, target 2026-09, h=1; first compare literal country codes; legacy mapping below reproduces old code folding continental Europe into DE',
    'old_rows':len(old),'new_store_rows':len(new),'new_aggregated_rows':len(agg),
    'matched_keys':len(matched),'equal_actual_keys':len(same),'different_actual_keys':int((~matched.actual_equal).sum()),
    'old':metrics(same.y_units,same.old_prediction),
    'new':{m:metrics(same.y_units,same[m]) for m in methods}}
legacy=new.copy()
legacy['site']=legacy.site.where(legacy.site.isin(['US','UK']),'DE')
legacy=legacy.groupby(keys,dropna=False)[['y_units']+methods].sum().reset_index()
aligned=old.merge(legacy,on=keys,how='inner',validate='one_to_one')
aligned['actual_equal']=np.isclose(aligned.old_actual,aligned.y_units,rtol=0,atol=.001)
same_legacy=aligned[aligned.actual_equal].copy()
report['legacy_aligned']={'mapping':'US/UK unchanged; DE/FR/ES/IT/NL combined as DE, then aggregate ASIN+SKU+site',
    'matched_keys':len(aligned),'equal_actual_keys':len(same_legacy),
    'different_actual_keys':int((~aligned.actual_equal).sum()),
    'matched_old_actual_sum':float(aligned.old_actual.sum()),'matched_new_actual_sum':float(aligned.y_units.sum()),
    'old':metrics(same_legacy.y_units,same_legacy.old_prediction),
    'new':{m:metrics(same_legacy.y_units,same_legacy[m]) for m in methods}}
same_legacy.to_csv(root/'analysis/old_new_september_legacy_same_actual.csv',index=False,encoding='utf-8-sig')
same.to_csv(root/'analysis/old_new_september_same_actual.csv',index=False,encoding='utf-8-sig')
(root/'analysis/old_new_september_comparison.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(report,ensure_ascii=False,indent=2))
