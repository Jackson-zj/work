"""Run the region-aggregated, fixed-traffic experiment without replacing prior artifacts."""
from pathlib import Path
import argparse
import hashlib
import json
import sys
import time
import numpy as np
import pandas as pd
import sklearn
from .data import load_source
from .features import build_origin_features,make_samples
from .region_rules import aggregate_regions,fixed_flow_rules,route_components,add_rule_predictions,selected_components,FLOW_RULES
from .run import evaluation_origins,fold_predictions,dump_json,coverage_table
from .evaluate import metrics_table,score,component_diagnostics,stability_groups
from .eu_report import previous_comparison,write_eu_report

FIXED=[rule+'__'+kind for rule in FLOW_RULES for kind in ['fixed_cvr','model_cvr']]
CONTROLS=['sales_last','learned_both_raw','learned_both','direct_raw','direct']
METHODS=FIXED+CONTROLS
ALIASES=['selected_fixed','selected_fixed_cvr','selected_model_cvr']


def experiment_fingerprint(manifest,code_dir=None):
    directory=Path(code_dir) if code_dir is not None else Path(__file__).parent
    names=['data.py','features.py','model.py','region_rules.py','run.py']
    code=b''.join((directory/name).read_bytes() for name in names)
    return hashlib.sha256(json.dumps(manifest,sort_keys=True).encode()+code+sklearn.__version__.encode()).hexdigest()


def choose_rules(metrics):
    result={}
    for h,g in metrics.groupby('horizon'):
        def best(kind=None):
            names=[m for m in FIXED if kind is None or m.endswith('__'+kind)]
            candidates=g[g.method.isin(names)&g.wape.notna()].sort_values(['wape','method'])
            if candidates.empty:raise ValueError('No fixed-rule validation score')
            return str(candidates.iloc[0].method)
        result[str(int(h))]={'selected':best(),'fixed_cvr':best('fixed_cvr'),'model_cvr':best('model_cvr')}
    return result


def export_columns(frame):
    metadata=['shop','asin','sku','site','msku','origin','target','horizon','y_units','y_sessions','y_cvr',
        'observed_months','route_status','base_sessions','base_cvr','origin_member_rows','origin_flow_complete',
        'sessions_daily_lag0','sales_daily_lag0','core_sessions','core_cvr','core_direct']
    names=metadata+METHODS+[c for c in ALIASES if c in frame]
    return frame[names].copy()


def main():
    p=argparse.ArgumentParser();p.add_argument('--output',default='outputs/eu_fixed_flow_h123_20261116')
    args=p.parse_args();root=Path(__file__).resolve().parents[1];out=(root/args.output).resolve();out.mkdir(parents=True,exist_ok=True)
    ds=out/'datasets';ds.mkdir(exist_ok=True);started=time.monotonic()
    source,source_quality,manifest=load_source(root,root/'outputs/datasets')
    d,quality=aggregate_regions(source);dump_json(out/'aggregation_quality.json',quality)
    d.to_parquet(ds/'monthly.parquet',index=False);d.to_csv(ds/'monthly.csv',index=False,encoding='utf-8-sig')
    f,schema=build_origin_features(d)
    f=f.merge(d[['shop','asin','month','member_rows','flow_complete']].rename(columns={
        'month':'origin','member_rows':'origin_member_rows','flow_complete':'origin_flow_complete'}),
        on=['shop','asin','origin'],how='left',validate='one_to_one')
    f.to_parquet(ds/'origin_features.parquet',index=False)
    dump_json(ds/'feature_schema.json',schema)
    fingerprint=experiment_fingerprint(manifest)
    cache=out/'fold_cache'/fingerprint[:12]
    snapshot=out/'source_snapshot';snapshot.mkdir(exist_ok=True)
    for path in Path(__file__).parent.glob('*.py'):(snapshot/path.name).write_bytes(path.read_bytes())
    dump_json(out/'run_manifest.json',{'fingerprint':fingerprint,'source_files':manifest,'aggregation_quality':quality,
        'python':sys.version,'sklearn':sklearn.__version__,'rules':FLOW_RULES,
        'continental_sites':['DE','FR','ES','IT','NL'],'key':['asin','sku','site'],
        'flow_completeness':'strict all source members known and no zero-session positive-unit conflict',
        'validation_origins':['2025-09','2025-10','2025-11','2025-12'],
        'test_reused_history':True,'model_features':'core','routing':'origin missing/conflicting -> last-sales; origin zero/zero -> zero'})
    samples={};val=[];audits=[]
    for h in [1,2,3]:
        s=make_samples(f,d,h);s['label_available']=s.y_units.notna();samples[h]=s
        s.to_parquet(ds/f'samples_h{h}.parquet',index=False);s.to_csv(ds/f'samples_h{h}.csv',index=False,encoding='utf-8-sig')
        for origin in evaluation_origins(h,'validation'):
            frame,logs=fold_predictions(s,schema,origin,h,['core'],cache);audits+=logs
            val.append(export_columns(add_rule_predictions(frame)))
    validation=pd.concat(val,ignore_index=True)
    validation.to_parquet(out/'validation_predictions.parquet',index=False)
    vm=metrics_table(validation,METHODS,['horizon']);vm.to_csv(out/'validation_metrics.csv',index=False,encoding='utf-8-sig')
    selection=choose_rules(vm);dump_json(out/'selection.json',selection);print('FROZEN',selection,flush=True)
    tests=[];finals=[]
    for h in [1,2,3]:
        chosen=selection[str(h)]
        for origin in evaluation_origins(h,'test'):
            frame,logs=fold_predictions(samples[h],schema,origin,h,['core'],cache);audits+=logs
            frame=add_rule_predictions(frame)
            for col,name in [('selected_fixed','selected'),('selected_fixed_cvr','fixed_cvr'),('selected_model_cvr','model_cvr')]:
                frame[col]=frame[chosen[name]]
            tests.append(export_columns(frame))
        origin=pd.Timestamp('2026-10-01')
        frame,logs=fold_predictions(samples[h],schema,origin,h,['core'],cache,save_models=out/'models');audits+=logs
        frame=add_rule_predictions(frame)
        for col,name in [('selected_fixed','selected'),('selected_fixed_cvr','fixed_cvr'),('selected_model_cvr','model_cvr')]:
            frame[col]=frame[chosen[name]]
        flow,cvr,status=selected_components(frame,chosen['selected'])
        export=export_columns(frame)
        export['predicted_sessions']=flow;export['predicted_unit_cvr']=cvr;export['forecast_units']=flow*cvr
        export['selected_method']=chosen['selected'];export['synthetic_sessions']=status=='sales_fallback'
        np.testing.assert_allclose(export.forecast_units,export.selected_fixed)
        finals.append(export)
    test=pd.concat(tests,ignore_index=True);final=pd.concat(finals,ignore_index=True)
    test.to_parquet(out/'test_predictions.parquet',index=False);test.to_csv(out/'test_predictions.csv',index=False,encoding='utf-8-sig')
    final.to_parquet(out/'forecast_h123.parquet',index=False);final.to_csv(out/'forecast_h123.csv',index=False,encoding='utf-8-sig')
    allmethods=METHODS+ALIASES
    metrics=metrics_table(test,allmethods,['horizon']);metrics.to_csv(out/'test_metrics.csv',index=False,encoding='utf-8-sig')
    for name,groups in [('test_monthly',['horizon','origin','target']),('test_by_site',['horizon','site']),('test_by_route',['horizon','route_status'])]:
        metrics_table(test,allmethods,groups).to_csv(out/(name+'.csv'),index=False,encoding='utf-8-sig')
    metrics_table(test[test.origin.le('2026-07-01')],allmethods,['horizon']).to_csv(out/'test_common_origins.csv',index=False,encoding='utf-8-sig')
    coverage=coverage_table(d,test);coverage.to_csv(out/'coverage.csv',index=False,encoding='utf-8-sig')
    flow_scores=[];diagnostics={}
    for h,g in test.groupby('horizon'):
        normal=g[g.route_status.eq('normal')].copy()
        # Recover origin features only for raw rule evaluation; synthetic fallback is deliberately excluded.
        full=normal.merge(samples[int(h)],on=['shop','asin','origin','horizon'],how='left',suffixes=('','_sample'),validate='one_to_one')
        rules=fixed_flow_rules(full)
        for name in FLOW_RULES:
            flow_scores.append({'horizon':int(h),'method':name,'scope':'normal_origin',**score(full.y_sessions,rules[name])})
        flow_scores.append({'horizon':int(h),'method':'model','scope':'normal_origin',**score(normal.y_sessions,normal.core_sessions)})
        flow,cvr,status=selected_components(full,selection[str(int(h))]['selected'])
        full['selected_flow']=flow;full['selected_cvr']=cvr
        diagnostics[str(int(h))]=component_diagnostics(full,'selected_flow','selected_cvr')
    pd.DataFrame(flow_scores).to_csv(out/'flow_metrics.csv',index=False,encoding='utf-8-sig')
    dump_json(out/'component_diagnostics.json',diagnostics)
    comparison=pd.DataFrame();old_path=root/'outputs/traffic_cvr_h123_20261116/test_predictions.parquet'
    if old_path.exists():
        comparison,previous_coverage=previous_comparison(pd.read_parquet(old_path),test)
        comparison.to_csv(out/'previous_comparison_metrics.csv',index=False,encoding='utf-8-sig')
        previous_coverage.to_csv(out/'previous_comparison_coverage.csv',index=False,encoding='utf-8-sig')
    dump_json(out/'training_audit.json',audits)
    verification={'training_cutoff':all(pd.Timestamp(a['max_training_target'])<=pd.Timestamp(a['origin']) for a in audits),
        'regions':sorted(d.site.unique())==['DE','UK','US'],
        'final_unique':not final.duplicated(['asin','sku','site','origin','horizon']).any(),
        'final_unknown_labels':bool(final.y_units.isna().all()),
        'final_product':bool(np.allclose(final.predicted_sessions*final.predicted_unit_cvr,final.forecast_units)),
        'same_metric_samples':bool(metrics.groupby('horizon').n.nunique().eq(1).all()),
        'origin_counts':{str(int(h)):int(g.origin.nunique()) for h,g in test.groupby('horizon')}}
    assert verification['origin_counts']=={'1':6,'2':5,'3':4}
    for _,r in metrics.iterrows():
        g=test[test.horizon.eq(r.horizon)&test.y_units.notna()]
        delta=g[r.method].to_numpy()-g.y_units.to_numpy()
        np.testing.assert_allclose(np.abs(delta).sum()/g.y_units.sum(),r.wape,rtol=1e-12)
        np.testing.assert_allclose(delta.sum()/g.y_units.sum(),r.bias,rtol=1e-12,atol=1e-12)
    verification['independent_metric_recompute']=True
    assert all(verification.values());dump_json(out/'verification.json',verification)
    write_eu_report(out,metrics,selection,quality,coverage,comparison)
    dump_json(out/'completion.json',{'seconds':round(time.monotonic()-started,2),'fits':len(audits),
        'test_rows':len(test),'forecast_rows':len(final),'forecast_targets':sorted(final.target.dt.strftime('%Y-%m').unique())})
    print('RESULT',metrics[metrics.method.isin(['sales_last','learned_both_raw','learned_both','direct','selected_fixed_cvr','selected_model_cvr','selected_fixed'])].to_string(index=False),flush=True)
    print('COMPLETE',out,flush=True)


if __name__=='__main__':main()
