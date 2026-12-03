"""Verify completed experiment and review-only changes without retraining."""
from pathlib import Path
import hashlib
import json
import sys
import numpy as np
import pandas as pd
import sklearn

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from forecast.data import load_source
from forecast.features import build_origin_features,make_samples
from forecast.region_rules import aggregate_regions
from forecast.model import ForecastModel
from forecast.eu_report import write_eu_report

out=ROOT/'outputs/eu_fixed_flow_h123_20261116';ds=out/'datasets'
source,_,manifest=load_source(ROOT,ROOT/'outputs/datasets')
original=pd.read_parquet(ds/'monthly.parquet')
fresh,quality=aggregate_regions(source)
pd.testing.assert_frame_equal(original,fresh[original.columns],check_dtype=False)
features,_=build_origin_features(fresh)
stored_features=pd.read_parquet(ds/'origin_features.parquet')
pd.testing.assert_frame_equal(stored_features[features.columns],features,check_dtype=False)
final=pd.read_parquet(out/'forecast_h123.parquet')
for h in [1,2,3]:
    samples=make_samples(features,fresh,h)
    current=samples[samples.origin.eq('2026-10-01')]
    stored=final[final.horizon.eq(h)]
    pd.testing.assert_frame_equal(current[['shop','asin']].reset_index(drop=True),stored[['shop','asin']].reset_index(drop=True),check_dtype=False)
    for kind,col in [('sessions','core_sessions'),('cvr','core_cvr'),('units','core_direct')]:
        model=ForecastModel.load(out/f'models/h{h}/core_{kind}.joblib')
        np.testing.assert_array_equal(model.predict(current),stored[col].to_numpy())
test=pd.read_parquet(out/'test_predictions.parquet')
metrics=pd.read_csv(out/'test_metrics.csv')
for _,row in metrics.iterrows():
    g=test[test.horizon.eq(row.horizon)&test.y_units.notna()]
    error=g[row.method].to_numpy()-g.y_units.to_numpy()
    assert np.isfinite(error).all() and len(g)==row.n
    np.testing.assert_allclose(np.abs(error).sum()/g.y_units.sum(),row.wape,rtol=1e-12)
    np.testing.assert_allclose(error.sum()/g.y_units.sum(),row.bias,rtol=1e-12,atol=1e-12)
audits=json.loads((out/'training_audit.json').read_text())
assert len(audits)==90 and all(pd.Timestamp(a['max_training_target'])<=pd.Timestamp(a['origin']) for a in audits)
assert sorted(final.target.dt.strftime('%Y-%m').unique())==['2026-11','2026-12','2027-01']
assert not final.duplicated(['asin','sku','site','origin','horizon']).any()
assert final.y_units.isna().all()
np.testing.assert_allclose(final.predicted_sessions*final.predicted_unit_cvr,final.forecast_units)
run=json.loads((out/'run_manifest.json').read_text(encoding='utf-8'))
assert run['source_files']==manifest
names=['data.py','features.py','model.py','region_rules.py']
original_fingerprint=hashlib.sha256(json.dumps(manifest,sort_keys=True).encode()+b''.join((out/'source_snapshot'/n).read_bytes() for n in names)+sklearn.__version__.encode()).hexdigest()
assert original_fingerprint==run['fingerprint']
# All current numeric values and predictions are unchanged; add only the observed-unit audit column.
fresh.to_parquet(ds/'monthly.parquet',index=False)
fresh.to_csv(ds/'monthly.csv',index=False,encoding='utf-8-sig')
(out/'aggregation_quality.json').write_text(json.dumps(quality,ensure_ascii=False,indent=2),encoding='utf-8')
selection=json.loads((out/'selection.json').read_text())
write_eu_report(out,metrics,selection,quality,pd.read_csv(out/'coverage.csv'),pd.read_csv(out/'previous_comparison_metrics.csv'))
verification={'all_original_aggregated_values_unchanged':True,'all_origin_features_unchanged':True,
    'nine_reloaded_models_match_all_final_rows':True,'sales_metrics_independently_recomputed':True,
    'source_hashes_unchanged':True,'original_training_code_fingerprint_verified':True,
    'all_training_labels_at_or_before_origin':True,'final_targets_and_products_verified':True,
    'review_fixes':['preserve observed units when aggregate label incomplete','include training orchestration in future cache fingerprint'],
    'retrained_for_review_fix':False,'prediction_changes':False}
(out/'post_review_verification.json').write_text(json.dumps(verification,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(verification,ensure_ascii=False,indent=2))
