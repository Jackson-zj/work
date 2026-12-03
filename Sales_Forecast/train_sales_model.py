"""Temporal LightGBM tuning, independent evaluation and full-data refit."""
import argparse
import hashlib
import importlib.metadata
import json
import platform
import time
from pathlib import Path

import lightgbm as lgb
import numpy as np
import optuna
import pandas as pd
from sales_model import TARGET, prepare, split_at, encode, metrics, predict

SEED = 20260917
CUTOFFS = ['2025-06', '2025-08']
TEST_CUTOFF = '2026-02'


def filter_training_horizons(frame, max_horizon):
    return frame.loc[frame['预测距离'].isin(range(1, max_horizon+1))].copy()


def dump(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')


def log(message):
    print(time.strftime('%H:%M:%S'), message, flush=True)


def percent(value):
    return '未定义（实际销量合计为零）' if value is None else f'{value:.2%}'


def clipped_mae(y, p):
    return 'clipped_mae', float(np.mean(np.abs(y-np.maximum(0,p)))), False


def fit_model(params, x, y, rounds, threads, valid=None):
    model = lgb.LGBMRegressor(**params, n_estimators=rounds, random_state=SEED,
        n_jobs=threads, verbosity=-1, deterministic=True, force_col_wise=True,
        subsample_freq=1, metric='None')
    kwargs = {}
    if valid is not None:
        kwargs = dict(eval_X=valid[0], eval_y=valid[1], eval_metric=clipped_mae,
                      callbacks=[lgb.early_stopping(100, verbose=False)])
    model.fit(x, y, **kwargs)
    return model


def sample_params(trial):
    objective = trial.suggest_categorical('objective', ['regression','regression_l1','tweedie'])
    params = dict(objective=objective,
        learning_rate=trial.suggest_float('learning_rate',.02,.1,log=True),
        num_leaves=trial.suggest_int('num_leaves',15,127),
        max_depth=trial.suggest_categorical('max_depth',[-1,4,5,6,7,8,9,10]),
        min_child_samples=trial.suggest_int('min_child_samples',100,2000,log=True),
        subsample=trial.suggest_float('subsample',.65,1),
        colsample_bytree=trial.suggest_float('colsample_bytree',.65,1),
        reg_alpha=trial.suggest_float('reg_alpha',1e-4,20,log=True),
        reg_lambda=trial.suggest_float('reg_lambda',1e-4,50,log=True))
    if objective == 'tweedie':
        params['tweedie_variance_power']=trial.suggest_float('tweedie_variance_power',1.1,1.9)
    return params


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--input',default='data/training_cleaned.csv')
    p.add_argument('--output',default='outputs/lightgbm_sales')
    p.add_argument('--trials',type=int,default=40)
    p.add_argument('--timeout',type=int,default=2700)
    p.add_argument('--max-rounds',type=int,default=2500)
    p.add_argument('--threads',type=int,default=8)
    p.add_argument('--max-horizon',type=int,choices=range(1,7),default=6,
                   help='Train one unified model using horizons 1 through this value')
    p.add_argument('--smoke',action='store_true',help='Use a 3%% sample, separate output required')
    a=p.parse_args()
    if a.smoke and Path(a.output).resolve()==Path('outputs/lightgbm_sales').resolve():
        p.error('Smoke mode requires a separate --output directory')
    started=time.monotonic()
    out=Path(a.output); out.mkdir(parents=True,exist_ok=True)
    source=Path(a.input)
    sha=hashlib.sha256(source.read_bytes()).hexdigest()
    raw=pd.read_csv(source)
    if a.smoke: raw=raw.sample(frac=.03,random_state=SEED).sort_index()
    d,features=prepare(raw)
    d=filter_training_horizons(d,a.max_horizon)
    log(f'Loaded {len(d):,} rows, {len(features)} features')
    manifest=dict(input=str(source.resolve()),sha256=sha,rows=len(d),features=features,
        seed=SEED,smoke=a.smoke,cutoffs=CUTOFFS,test_cutoff=TEST_CUTOFF,
        max_rounds=a.max_rounds,threads=a.threads,max_horizon=a.max_horizon)
    manifest_path=out/'run_manifest.json'
    if manifest_path.exists() and json.loads(manifest_path.read_text(encoding='utf-8'))!=manifest:
        raise ValueError('Output belongs to a different run configuration; choose a new directory')
    dump(manifest_path,manifest)
    folds=[]; splits=[]
    for cutoff in CUTOFFS:
        tr,va=split_at(d,cutoff)
        x,schema=encode(tr,features); v,_=encode(va,features,schema)
        if tr.empty or va.empty: raise ValueError('Empty temporal fold')
        if va['_target'].max() > pd.Period(TEST_CUTOFF,freq='M').ordinal:
            raise ValueError('Tuning labels overlap the independent test period')
        if va[TARGET].sum() == 0:
            raise ValueError('Cannot tune WAPE on a zero-total validation fold')
        folds.append((x,tr[TARGET],v,va[TARGET]))
        splits.append(dict(cutoff=cutoff,train_rows=len(tr),validation_rows=len(va),
            max_train_target=str(pd.Period(ordinal=int(tr['_target'].max()),freq='M'))))
    dump(out/'data_report.json', dict(rows=len(d),columns=list(raw),
        missing=raw.isna().sum().to_dict(),zero_label_fraction=float(d[TARGET].eq(0).mean()),
        label_summary=d[TARGET].describe(percentiles=[.5,.9,.95,.99]).to_dict(),splits=splits))

    def evaluate(params):
        scores=[]; iterations=[]; numerator=0.; denominator=0.
        for x,y,v,vy in folds:
            model=fit_model(params,x,y,a.max_rounds,a.threads,(v,vy))
            pred=np.maximum(0,model.predict(v))
            score=metrics(vy,pred); scores.append(score)
            numerator+=score['mae']*len(vy); denominator+=score['actual_total']
            iterations.append(int(model.best_iteration_))
        return numerator/denominator,iterations,scores

    baseline_path=out/'default_baseline.json'
    if baseline_path.exists():
        default=json.loads(baseline_path.read_text(encoding='utf-8'))
    else:
        begin=time.monotonic()
        value,iterations,scores=evaluate(dict(objective='regression'))
        default=dict(wape=value,iterations=iterations,folds=scores,seconds=time.monotonic()-begin)
        dump(baseline_path,default)
    log(f'Default baseline WAPE={default["wape"]:.4f}, time={default["seconds"]:.1f}s')
    optuna.logging.set_verbosity(optuna.logging.WARNING)
    study=optuna.create_study(study_name='sales',direction='minimize',
        storage='sqlite:///'+(out/'search.sqlite3').resolve().as_posix(),load_if_exists=True,
        sampler=optuna.samplers.TPESampler(seed=SEED))
    if not study.trials:
        for obj in ['regression','regression_l1','tweedie']:
            study.enqueue_trial(dict(objective=obj,learning_rate=.05,num_leaves=31,max_depth=-1,
                min_child_samples=200,subsample=.9,colsample_bytree=.9,reg_alpha=.1,reg_lambda=1,
                **({'tweedie_variance_power':1.5} if obj=='tweedie' else {})))

    def objective(trial):
        tick=time.monotonic()
        score,iters,fold_scores=evaluate(sample_params(trial))
        trial.set_user_attr('iterations',iters)
        trial.set_user_attr('fold_metrics',fold_scores)
        trial.set_user_attr('seconds',time.monotonic()-tick)
        log(f'Trial {trial.number+1}: WAPE={score:.4f}; trees={iters}; {time.monotonic()-tick:.1f}s')
        return score

    def checkpoint(study,trial):
        study.trials_dataframe().to_csv(out/'search_trials.csv',index=False,encoding='utf-8-sig')

    completed=sum(t.state==optuna.trial.TrialState.COMPLETE for t in study.trials)
    remaining=max(0,a.trials-completed)
    if remaining:
        study.optimize(objective,n_trials=remaining,timeout=a.timeout,callbacks=[checkpoint])
    complete=[t for t in study.trials if t.state==optuna.trial.TrialState.COMPLETE]
    if complete and study.best_value<default['wape']:
        best=study.best_trial
        params=best.params; iterations=best.user_attrs['iterations']; cv_wape=best.value
        selected='optuna'; cv_scores=best.user_attrs['fold_metrics']
    else:
        params=dict(objective='regression'); iterations=default['iterations']; cv_wape=default['wape']
        selected='default_baseline'; cv_scores=default['folds']
    rounds=max(1,int(np.median(iterations)))
    dump(out/'best_params.json',dict(parameters=params,n_estimators=rounds,selection=selected,
        cv_wape=cv_wape,cv_folds=cv_scores,completed_trials=len(complete)))
    log(f'Selected {selected}, WAPE={cv_wape:.4f}, fixed trees={rounds}; evaluating untouched test')

    tr,te=split_at(d,TEST_CUTOFF)
    x,schema=encode(tr,features); tx,_=encode(te,features,schema)
    evaluation_model=fit_model(params,x,tr[TARGET],rounds,a.threads)
    pred=np.maximum(0,evaluation_model.predict(tx))
    evaluation_model.booster_.save_model(str(out/'evaluation_model.txt'))
    dump(out/'evaluation_metadata.json',dict(features=features,categories=schema,cutoff=TEST_CUTOFF))
    test_metrics=metrics(te[TARGET],pred)
    baselines={}
    predictions=te[[c for c in ['asin','自定义sku','当前年月','目标月','预测距离','站点',TARGET] if c in te]].copy()
    predictions['目标年月']=[str(pd.Period(ordinal=int(v),freq='M')) for v in te['_target']]
    predictions['预测月销量']=pred
    for col in ['近一月销量','近三月平均销量']:
        fill=float(tr[col].median())
        if not np.isfinite(fill): fill=float(tr[TARGET].median())
        base=te[col].fillna(fill).clip(lower=0).to_numpy()
        baselines[col]=dict(**metrics(te[TARGET],base),missing_fallback=fill)
        predictions['基线_'+col]=base
    predictions.to_csv(out/'test_predictions.csv',index=False,encoding='utf-8-sig')
    groups=[]
    for col in ['预测距离','站点']:
        for value,g in predictions.groupby(col,observed=True):
            groups.append(dict(group_by=col,group=str(value),**metrics(g[TARGET],g['预测月销量'])))
    pd.DataFrame(groups).to_csv(out/'test_group_metrics.csv',index=False,encoding='utf-8-sig')
    result=dict(test_cutoff=TEST_CUTOFF,train_rows=len(tr),test_rows=len(te),model=test_metrics,
        naive_baselines=baselines,groups=groups,cv_wape=cv_wape,default_cv_wape=default['wape'],
        completed_trials=len(complete),selected=selected,rounds=rounds)
    dump(out/'evaluation.json',result)
    log(f'Test WAPE={percent(test_metrics["wape"])}, MAE={test_metrics["mae"]:.3f}; full refit')
    full_x,full_schema=encode(d,features)
    final=fit_model(params,full_x,d[TARGET],rounds,a.threads)
    final.booster_.save_model(str(out/'model.txt'))
    versions={name:importlib.metadata.version(name) for name in
              ['lightgbm','optuna','pandas','numpy','scikit-learn','scipy']}
    metadata=dict(features=features,categories=full_schema,parameters=params,n_estimators=rounds,
        rows=len(d),seed=SEED,input_sha256=sha,versions=versions,python=platform.python_version(),
        model_type='unified_horizon',supported_horizons=list(range(1,a.max_horizon+1)),
        trained_through_target=str(pd.Period(ordinal=int(d['_target'].max()),freq='M')),
        prediction_postprocessing='clip lower bound to zero; retain decimals')
    dump(out/'metadata.json',metadata)
    sample=d.sample(n=min(1000,len(d)),random_state=SEED)
    before=np.maximum(0,final.predict(encode(sample,features,full_schema)[0]))
    after=predict(sample,out)
    np.testing.assert_allclose(before,after,rtol=1e-12,atol=1e-12)
    assert hashlib.sha256(source.read_bytes()).hexdigest()==sha
    importance=pd.DataFrame(dict(feature=features,gain=final.booster_.feature_importance('gain'),
        split_count=final.booster_.feature_importance('split'))).sort_values('gain',ascending=False)
    importance.to_csv(out/'feature_importance.csv',index=False,encoding='utf-8-sig')
    (out/'requirements-lock.txt').write_text('\n'.join(f'{k}=={v}' for k,v in versions.items())+'\n',encoding='utf-8')
    elapsed=time.monotonic()-started
    lines=['# LightGBM 销量预测训练结果','',
        f'输入：{source}；{len(d):,} 条样本，{len(features)} 个特征。',
        '排除 asin、自定义sku、当前年月；目标月销量仅作为标签。数值缺失保留，类别映射随模型保存。','',
        '## 调参与独立测试','',
        f'完成 {len(complete)} 个候选；选择来源：{selected}；两个时间回测起点为 {"、".join(CUTOFFS)}。',
        f'默认模型回测 WAPE：{default["wape"]:.2%}；所选模型：{cv_wape:.2%}。',
        f'固定树数：{rounds}。参数：`{json.dumps(params,ensure_ascii=False)}`。','',
        f'独立测试起点 2026-02，训练 {len(tr):,} 行，测试 {len(te):,} 行，'
        f'预测距离覆盖1～{a.max_horizon}。',
        '训练标签不晚于回测起点；测试集未用于调参、早停或树数选择。','',
        '|方法|WAPE|MAE|RMSE|总量偏差|','|---|---:|---:|---:|---:|']
    for name,m in [('LightGBM',test_metrics),*baselines.items()]:
        lines.append(f'|{name}|{percent(m["wape"])}|{m["mae"]:.3f}|{m["rmse"]:.3f}|{percent(m["bias"])}|')
    lines+=['','WAPE 是绝对误差总和/实际销量总和，并非准确率。预测值已截断到非负，未四舍五入。',
        '逐预测距离和站点的指标见 test_group_metrics.csv；逐条独立测试预测见 test_predictions.csv。','',
        '## 交付与限制','',
        '- model.txt 是全部样本重训的交付模型；metadata.json 保存特征顺序和类别映射。',
        '- evaluation_model.txt 是独立测试所用模型；以上测试指标不代表全量模型的独立评估。',
        '- search.sqlite3 与 search_trials.csv 保存搜索过程；best_params.json 保存选定参数。',
        '- feature_importance.csv 是全量模型的重要性，不代表因果关系。',
        '- 同一产品的不同预测距离共享实际销量，指标反映多预测距离任务，不能将这些行当成独立商品月求业务销量。',
        '- 缺失销量基线使用测试前训练集的中位数回退；未知类别在推理时作为缺失处理。',
        '- 仅在给定搜索空间和预算内选择较优参数，不保证全局最优；近期单个起点不能覆盖所有季节。',
        f'- 保存加载一致性：{len(sample)} 行，误差容限 1e-12，通过；输入哈希未改变。',
        f'- 本次运行耗时：{elapsed/60:.1f} 分钟。','',
        '训练：`.venv-sales/Scripts/python train_sales_model.py`',
        '预测：`.venv-sales/Scripts/python predict_sales.py --input 待预测.csv --output outputs/predictions.csv`',
        '待预测文件须包含全部 16 个特征，字段与训练 CSV 一致，无需提供标签。']
    (out/'report.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    dump(out/'verification.json',dict(reload_rows=len(sample),reload_equal=True,input_unchanged=True,
        elapsed_seconds=elapsed,completed_at=time.strftime('%Y-%m-%d %H:%M:%S')))
    log(f'COMPLETE {out.resolve()} in {elapsed:.1f}s')


if __name__=='__main__': main()
