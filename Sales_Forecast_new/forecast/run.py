"""Run: python -m forecast.run --output outputs/traffic_cvr_h123_20261116"""
from pathlib import Path
import argparse
import hashlib
import json
import platform
import sys
import time
import numpy as np
import pandas as pd
import sklearn
from .data import load_source
from .features import build_origin_features,make_samples,training_rows
from .model import ForecastModel
from .evaluate import score,metrics_table,aggregate_score,component_diagnostics

VARIANTS=['core','extended','no_sales']
BASELINES=['baseline_last','baseline_seasonal','baseline_split']
TEST_METHODS=BASELINES+['split_pure','split_selected','direct_selected','selected_overall']


def dump_json(path,value):
    Path(path).parent.mkdir(parents=True,exist_ok=True)
    Path(path).write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False,default=str),encoding='utf-8')


def evaluation_origins(horizon,phase):
    if phase=='validation':return list(pd.date_range('2025-09-01','2025-12-01',freq='MS'))
    return [o for o in pd.date_range('2026-04-01','2026-09-01',freq='MS')
            if o+pd.DateOffset(months=horizon)<=pd.Timestamp('2026-10-01')]


def select_methods(metrics):
    selections={}
    for horizon,g in metrics.groupby('horizon'):
        def best(names):
            x=g[g.method.isin(names)&g.wape.notna()].sort_values(['wape','method'])
            if x.empty: raise ValueError('No valid validation methods')
            return str(x.iloc[0].method)
        pure=[m for m in g.method if m.endswith('_split') and not m.startswith('baseline_')]
        splits=[m for m in g.method if any(m.endswith(x) for x in ['_split','_flow','_cvr_only','_blend'])]
        direct=[m for m in g.method if m.endswith('_direct')]
        selections[str(int(horizon))]={'split_pure':best(pure),'split_selected':best(splits),
            'direct_selected':best(direct),'selected_overall':best(list(g.method))}
    return selections


def add_methods(frame,variant):
    flow=frame[variant+'_sessions'];rate=frame[variant+'_cvr']
    frame[variant+'_split']=flow*rate
    frame[variant+'_flow']=flow*frame.base_cvr
    frame[variant+'_cvr_only']=frame.base_sessions*rate
    frame[variant+'_blend']=((flow+frame.base_sessions)/2)*((rate+frame.base_cvr)/2)
    return frame


def needed_variants(selection):
    return [v for v in VARIANTS if any(str(m).startswith(v+'_') for m in selection.values())]


def chosen_components(frame,method):
    if method=='baseline_split':return frame.base_sessions,frame.base_cvr
    for variant in VARIANTS:
        if not method.startswith(variant+'_'):continue
        flow=frame[variant+'_sessions'];rate=frame[variant+'_cvr']
        if method.endswith('_flow'):return flow,frame.base_cvr
        if method.endswith('_cvr_only'):return frame.base_sessions,rate
        if method.endswith('_blend'):return (flow+frame.base_sessions)/2,(rate+frame.base_cvr)/2
        if method.endswith('_split'):return flow,rate
    raise ValueError('No traffic/CVR decomposition for '+method)


def fold_predictions(samples,schema,origin,horizon,variants,cache,save_models=None):
    train=training_rows(samples,origin)
    if len(train) and not train.target.le(origin).all():raise AssertionError('training label beyond origin')
    current=samples.loc[samples.origin.eq(origin)].copy()
    if current.empty:raise ValueError('Empty origin '+str(origin))
    audit=[]
    for variant in variants:
        path=cache/f'h{horizon}_{origin:%Y%m}_{variant}.parquet'
        ap=path.with_suffix('.json')
        if path.exists() and ap.exists() and save_models is None:
            cached=pd.read_parquet(path)
            if not cached[['shop','asin']].reset_index(drop=True).equals(current[['shop','asin']].reset_index(drop=True)):
                raise ValueError('fold cache row mismatch')
            for col in [variant+'_sessions',variant+'_cvr',variant+'_direct']:
                current[col]=cached[col].to_numpy()
            audit.extend(json.loads(ap.read_text(encoding='utf-8')))
        else:
            variant_audit=[]
            for kind,suffix in [('sessions','sessions'),('cvr','cvr'),('units','direct')]:
                started=time.monotonic()
                model=ForecastModel(kind,schema[variant]).fit(train)
                current[variant+'_'+suffix]=model.predict(current)
                entry={'origin':str(origin.date()),'horizon':horizon,'variant':variant,'kind':kind,
                    'fit_rows':model.fit_rows,'max_training_target':model.max_training_target,
                    'features':len(model.active_features),'seconds':round(time.monotonic()-started,3)}
                print('FIT',entry,flush=True)
                audit.append(entry);variant_audit.append(entry)
                if save_models is not None:
                    model_path=save_models/f'h{horizon}'/f'{variant}_{kind}.joblib'
                    model.save(model_path)
                    restored=ForecastModel.load(model_path)
                    np.testing.assert_array_equal(model.predict(current.iloc[:20]),restored.predict(current.iloc[:20]))
            cache.mkdir(parents=True,exist_ok=True)
            current[['shop','asin',variant+'_sessions',variant+'_cvr',variant+'_direct']].to_parquet(path,index=False)
            dump_json(ap,variant_audit)
        add_methods(current,variant)
    return current,audit


def compact_frame(frame,variants):
    cols=['shop','asin','site','msku','sku','category','origin','target','horizon','y_units','y_sessions','y_cvr',
          'observed_months','sessions_daily_lag0','sales_daily_lag0','unit_cvr_lag0',
          'sessions_daily_recent_ratio','sessions_daily_std3','sessions_daily_mean3',
          'base_sessions','base_cvr','rule_fallback']+BASELINES
    for v in variants:cols += [v+'_'+s for s in ['sessions','cvr','direct','split','flow','cvr_only','blend']]
    return frame[cols].copy()


def coverage_table(d,current):
    records=[]
    for (h,o,t),g in current.groupby(['horizon','origin','target']):
        actual=d[d.month.eq(t)]
        known=g.y_units.notna()
        all_units=float(actual.units.sum())
        covered=float(g.y_units.sum())
        records.append({'horizon':int(h),'origin':str(o.date()),'target':str(t.date()),
            'forecast_rows':len(g),'known_actual_rows':int(known.sum()),'unknown_actual_rows':int((~known).sum()),
            'target_actual_rows':len(actual),'covered_actual_units':covered,'all_identifiable_target_units':all_units,
            'unit_coverage':covered/all_units if all_units else None,
            'target_new_or_returning_units':all_units-covered})
    return pd.DataFrame(records)


def write_report(out,test,metrics,monthly,selection,coverage,diagnostics,validation):
    lines=['# 多距离流量与件数转化率训练结果','',
        '原点特征、分距离直接预测。参数/特征/方法只按 2025-09—12 原点的验证结果选择；最晚验证标签为 2026-03。',
        '测试原点 2026-04—09，仅统计截至 2026-10 已到达标签：h=1/2/3 分别 6/5/4 折。后续折使用此前已到达实际扩窗重训，不使用未来中间月实际。','',
        'WAPE 为绝对误差之和/实际件数之和；表中为商品层误差，不是站点汇总误差。标签未知不计为零。','',
        '| 距离 | 方法 | WAPE | Bias | 已知实际样本 |','|---|---|---:|---:|---:|']
    for _,r in metrics.iterrows():
        lines.append(f'| h={int(r.horizon)} | {r.method} | {r.wape:.2%} | {r.bias:.2%} | {int(r.n):,} |')
    lines+=['','## 验证期冻结的选择','', '```json',json.dumps(selection,ensure_ascii=False,indent=2),'```','',
        '`split_pure` 为两个分量均用模型；`split_selected` 允许只学习一项或与稳定基线融合；`direct_selected` 为同特征的新训练直接销量模型。',
        '`selected_overall` 由验证期选择所有候选中最优方法，测试成绩不能反向更换这一选择。','',
        '## 每月结果','', '| 距离 | 原点 | 目标月 | 方法 | WAPE | Bias |','|---|---|---|---|---:|---:|']
    for _,r in monthly[monthly.method.isin(['baseline_last','baseline_split','split_pure','split_selected','direct_selected'])].iterrows():
        lines.append(f'| {int(r.horizon)} | {str(r.origin)[:7]} | {str(r.target)[:7]} | {r.method} | {r.wape:.2%} | {r.bias:.2%} |')
    lines+=['','## 数据与解释边界','',
        '- 没有旧版库存模型预测文件，本次 direct 对照是新训练模型，不代表旧版系统成绩。',
        '- 预测对象是原点存在的有效 ASIN。目标月整行缺失时实际未知；原点未知新品的销量另报，不能提前预测未知身份。',
        '- 2024-01—04 流量全缺，不填零；模型没有库存信息，预测已实现销售，不能识别缺货截断的需求。',
        '- 高流量/成熟商品的流量及转化更稳定，但条件期望乘积不一定等于销量条件期望；以最终销量评分检验。',
        '- 扩展价格/广告字段是最终历史报表，可能事后回填；核心与扩展验证分开，没有历史冻结快照不能证明严格的实时可得性。',
        '- 组件诊断中的实际 Sessions 或实际 CVR 只用于事后定位误差，绝不用于可部署预测。',
        '- 11 月实际尚未包含在数据中；最终文件为截至 2026-10 原点的 2026-11、12 与 2027-01 整月预测。','',
        '## 文件','',
        '- `validation_metrics.csv`：所有候选验证成绩；`selection.json`：冻结选择。',
        '- `test_predictions.parquet`/`.csv`：逐商品测试预测；`test_metrics.csv`：总体；`test_monthly.csv`：逐月。',
        '- `test_common_origins.csv`：共同原点 2026-04—07；`test_groups.csv`：原点可得分组；`aggregate_metrics.csv`：站点和 SKU 汇总层。',
        '- `coverage.csv`：预测池、未知实际与原点未知新品覆盖；`component_diagnostics.json`：组件及 oracle 诊断。',
        '- `forecast_h123.csv`：最终三个月预测；`models/`：各距离模型；`training_audit.json`：每折标签截止与训练行数。',
        '- `../datasets/`：清洗月表、原点特征及每个距离的训练样本（包含标签可用标记）和源文件哈希。','',
        '复现：`python -m forecast.run --output '+out.as_posix()+'`。同一源哈希/模型代码可复用折缓存，移除该运行目录的 fold_cache 可从头重训。']
    (out/'report.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--output',default='outputs/traffic_cvr_h123_20261116')
    args=parser.parse_args();root=Path(__file__).resolve().parents[1];out=(root/args.output).resolve();out.mkdir(parents=True,exist_ok=True)
    start=time.monotonic()
    d,quality,manifest=load_source(root,root/'outputs/datasets')
    fingerprint=hashlib.sha256(json.dumps(manifest,sort_keys=True).encode()+b''.join((Path(__file__).parent/p).read_bytes() for p in ['data.py','features.py','model.py'])).hexdigest()
    cache=out/'fold_cache'/fingerprint[:12]
    f,schema=build_origin_features(d)
    f.to_parquet(root/'outputs/datasets/origin_features.parquet',index=False)
    dump_json(root/'outputs/datasets/feature_schema.json',schema)
    dump_json(out/'run_manifest.json',{'source_files':manifest,'fingerprint':fingerprint,'quality':quality,
        'python':sys.version,'platform':platform.platform(),'sklearn':sklearn.__version__,
        'protocol':'validation origins 2025-09..12; test origins 2026-04..09; freeze before test',
        'model_params':{'loss':'poisson','max_iter':100,'max_leaf_nodes':15,'learning_rate':.07,'min_samples_leaf':50,'l2_regularization':15,'early_stopping':False},
        'variants':VARIANTS})
    samples={};validation_frames=[];audit=[]
    for h in [1,2,3]:
        s=make_samples(f,d,h);s['label_available']=s.y_units.notna()
        s.to_parquet(root/f'outputs/datasets/samples_h{h}.parquet',index=False);samples[h]=s
        for origin in evaluation_origins(h,'validation'):
            frame,logs=fold_predictions(s,schema,origin,h,VARIANTS,cache)
            validation_frames.append(compact_frame(frame,VARIANTS));audit+=logs
    validation=pd.concat(validation_frames,ignore_index=True)
    validation.to_parquet(out/'validation_predictions.parquet',index=False)
    val_methods=BASELINES+[v+'_'+m for v in VARIANTS for m in ['split','flow','cvr_only','blend','direct']]
    val_metrics=metrics_table(validation,val_methods,['horizon'])
    val_metrics.to_csv(out/'validation_metrics.csv',index=False,encoding='utf-8-sig')
    selections=select_methods(val_metrics);dump_json(out/'selection.json',selections)
    print('FROZEN_SELECTION',json.dumps(selections),flush=True)
    tests=[];finals=[]
    for h in [1,2,3]:
        selection=selections[str(h)];variants=needed_variants(selection)
        for origin in evaluation_origins(h,'test'):
            frame,logs=fold_predictions(samples[h],schema,origin,h,variants,cache);audit+=logs
            for name,method in selection.items():frame[name]=frame[method]
            flow,rate=chosen_components(frame,selection['split_pure'])
            frame['pure_sessions']=flow;frame['pure_cvr']=rate
            flow,rate=chosen_components(frame,selection['split_selected'])
            frame['selected_sessions']=flow;frame['selected_cvr']=rate
            export=compact_frame(frame,variants)
            for c in list(selection)+['pure_sessions','pure_cvr','selected_sessions','selected_cvr']:export[c]=frame[c]
            tests.append(export)
        origin=pd.Timestamp('2026-10-01')
        frame,logs=fold_predictions(samples[h],schema,origin,h,variants,cache,save_models=out/'models');audit+=logs
        for name,method in selection.items():frame[name]=frame[method]
        flow,rate=chosen_components(frame,selection['split_selected']);frame['predicted_sessions']=flow;frame['predicted_unit_cvr']=rate
        flow,rate=chosen_components(frame,selection['split_pure']);frame['pure_sessions']=flow;frame['pure_cvr']=rate
        export=compact_frame(frame,variants)
        for c in list(selection)+['predicted_sessions','predicted_unit_cvr','pure_sessions','pure_cvr']:export[c]=frame[c]
        export['selected_split_method']=selection['split_selected'];export['selected_overall_method']=selection['selected_overall']
        export['origin_flow_missing']=frame.sessions_daily_lag0.isna()
        export['forecast_units']=frame.split_selected
        np.testing.assert_allclose(export.forecast_units,export.predicted_sessions*export.predicted_unit_cvr)
        finals.append(export)
    test=pd.concat(tests,ignore_index=True);final=pd.concat(finals,ignore_index=True)
    test.to_parquet(out/'test_predictions.parquet',index=False);test.to_csv(out/'test_predictions.csv',index=False,encoding='utf-8-sig')
    final.to_csv(out/'forecast_h123.csv',index=False,encoding='utf-8-sig');final.to_parquet(out/'forecast_h123.parquet',index=False)
    metrics=metrics_table(test,TEST_METHODS,['horizon']);metrics.to_csv(out/'test_metrics.csv',index=False,encoding='utf-8-sig')
    monthly=metrics_table(test,TEST_METHODS,['horizon','origin','target']);monthly.to_csv(out/'test_monthly.csv',index=False,encoding='utf-8-sig')
    common=metrics_table(test[test.origin.le('2026-07-01')],TEST_METHODS,['horizon']);common.to_csv(out/'test_common_origins.csv',index=False,encoding='utf-8-sig')
    test['history_group']=np.where(test.observed_months.ge(12),'12plus','under12')
    test['flow_group']=pd.cut(test.sessions_daily_lag0,bins=[-1,0,100/31,1000/31,np.inf],labels=['zero','low','medium','high']).astype('string').fillna('missing')
    test['sales_group']=pd.cut(test.sales_daily_lag0,bins=[-1,0,1,5,np.inf],labels=['zero','up_to_1daily','1to5daily','over5daily']).astype('string').fillna('missing')
    group_tables=[]
    for group in ['site','history_group','flow_group','sales_group']:
        g=metrics_table(test,TEST_METHODS,['horizon',group]);g=g.rename(columns={group:'group_value'});g['group_type']=group;group_tables.append(g)
    pd.concat(group_tables,ignore_index=True).to_csv(out/'test_groups.csv',index=False,encoding='utf-8-sig')
    aggregates=[]
    for h,g in test.groupby('horizon'):
        for level,keys in [('site',['origin','target','site']),('sku',['origin','target','sku'])]:
            known=g[g.sku.notna()&g.sku.ne('-')] if level=='sku' else g
            for method in TEST_METHODS:
                aggregates.append({'horizon':int(h),'level':level,'method':method,**aggregate_score(known,method,keys)})
    pd.DataFrame(aggregates).to_csv(out/'aggregate_metrics.csv',index=False,encoding='utf-8-sig')
    coverage=coverage_table(d,test);coverage.to_csv(out/'coverage.csv',index=False,encoding='utf-8-sig')
    diagnostics={str(h):{'pure':component_diagnostics(g,'pure_sessions','pure_cvr'),
                         'selected':component_diagnostics(g,'selected_sessions','selected_cvr')} for h,g in test.groupby('horizon')}
    dump_json(out/'component_diagnostics.json',diagnostics);dump_json(out/'training_audit.json',audit)
    write_report(out,test,metrics,monthly,selections,coverage,diagnostics,val_metrics)
    dump_json(out/'completion.json',{'elapsed_seconds':round(time.monotonic()-start,2),'test_rows':len(test),
        'final_rows':len(final),'final_targets':sorted(final.target.dt.strftime('%Y-%m').unique()),
        'training_label_cutoff_verified':all(pd.Timestamp(x['max_training_target'])<=pd.Timestamp(x['origin']) for x in audit)})
    from .finalize import finalize
    finalize(out,root/'outputs/datasets')
    print('TEST_METRICS',metrics.to_string(index=False),flush=True)
    print('COMPLETE',out,round(time.monotonic()-start,1),'seconds',flush=True)


if __name__=='__main__':main()
