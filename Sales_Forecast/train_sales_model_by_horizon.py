"""Tune and train LightGBM models for prediction horizons 1-2 and 3."""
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

from sales_model import (TARGET, HORIZON_GROUPS, encode, metrics, predict_grouped,
                         prepare, split_at)
from train_sales_model import (CUTOFFS, TEST_CUTOFF, SEED, dump, fit_model,
                               log, percent, sample_params)


def dump_atomic(path, value):
    path = Path(path)
    temporary = path.with_name(path.name+'.tmp')
    dump(temporary, value)
    temporary.replace(path)


def begin_versioned_run(out, version=None):
    out = Path(out)
    version = version or time.strftime('%Y%m%d-%H%M%S')
    version_dir = out/'versions'/version
    version_dir.mkdir(parents=True, exist_ok=False)
    dump_atomic(out/'run_status.json', dict(status='in_progress', version=version,
        started_at=time.strftime('%Y-%m-%d %H:%M:%S')))
    return version, version_dir


def metric_change(candidate, baseline):
    if candidate is None or baseline is None or baseline == 0:
        return None, None
    return candidate-baseline, candidate/baseline-1


def signed_percent(value):
    return '未定义' if value is None else f'{value:+.2%}'


def select_group(frame, horizons):
    return frame.loc[frame['预测距离'].isin(horizons)].copy()


def tune_group(d, features, name, horizons, out, args, seed_params):
    group_dir = out/name
    group_dir.mkdir(parents=True, exist_ok=True)
    gd = select_group(d, horizons)
    folds, splits = [], []
    for cutoff in CUTOFFS:
        train, valid = split_at(gd, cutoff)
        if train.empty or valid.empty:
            raise ValueError(f'Empty temporal fold for {name} at {cutoff}')
        if valid['_target'].max() > pd.Period(TEST_CUTOFF, freq='M').ordinal:
            raise ValueError(f'Tuning labels overlap comparison period for {name}')
        if valid[TARGET].sum() == 0:
            raise ValueError(f'Cannot tune WAPE on zero-total fold for {name}')
        x, schema = encode(train, features)
        vx, _ = encode(valid, features, schema)
        folds.append((x, train[TARGET], vx, valid[TARGET]))
        splits.append(dict(cutoff=cutoff, train_rows=len(train), validation_rows=len(valid),
                           validation_horizons=sorted(valid['预测距离'].unique().tolist())))

    def evaluate(params):
        scores, iterations = [], []
        absolute_error = actual = 0.0
        for x, y, vx, vy in folds:
            model = fit_model(params, x, y, args.max_rounds, args.threads, (vx, vy))
            score = metrics(vy, model.predict(vx))
            scores.append(score)
            absolute_error += score['mae'] * score['n']
            actual += score['actual_total']
            iterations.append(int(model.best_iteration_))
        return absolute_error/actual, iterations, scores

    baseline_path = group_dir/'default_baseline.json'
    if baseline_path.exists():
        baseline = json.loads(baseline_path.read_text(encoding='utf-8'))
    else:
        tick = time.monotonic()
        value, iterations, scores = evaluate(dict(objective='regression'))
        baseline = dict(wape=value, iterations=iterations, folds=scores,
                        seconds=time.monotonic()-tick)
        dump(baseline_path, baseline)
    log(f'{name} default WAPE={baseline["wape"]:.4f}')

    study = optuna.create_study(study_name=name, direction='minimize',
        storage='sqlite:///'+(group_dir/'search.sqlite3').resolve().as_posix(),
        load_if_exists=True, sampler=optuna.samplers.TPESampler(seed=SEED))
    if not study.trials:
        study.enqueue_trial(seed_params)
        for objective in ['regression', 'regression_l1', 'tweedie']:
            trial = dict(objective=objective, learning_rate=.05, num_leaves=31,
                         max_depth=-1, min_child_samples=200, subsample=.9,
                         colsample_bytree=.9, reg_alpha=.1, reg_lambda=1.)
            if objective == 'tweedie':
                trial['tweedie_variance_power'] = 1.5
            study.enqueue_trial(trial)

    def objective(trial):
        tick = time.monotonic()
        value, iterations, scores = evaluate(sample_params(trial))
        trial.set_user_attr('iterations', iterations)
        trial.set_user_attr('fold_metrics', scores)
        trial.set_user_attr('seconds', time.monotonic()-tick)
        log(f'{name} trial {trial.number+1}: WAPE={value:.4f}; trees={iterations}')
        return value

    def checkpoint(study, trial):
        study.trials_dataframe().to_csv(group_dir/'search_trials.csv', index=False,
                                         encoding='utf-8-sig')

    completed = sum(t.state == optuna.trial.TrialState.COMPLETE for t in study.trials)
    if completed < args.trials:
        study.optimize(objective, n_trials=args.trials-completed, timeout=args.timeout,
                       callbacks=[checkpoint])
    complete = [t for t in study.trials if t.state == optuna.trial.TrialState.COMPLETE]
    if complete and study.best_value < baseline['wape']:
        best = study.best_trial
        params, iterations = best.params, best.user_attrs['iterations']
        cv_wape, cv_scores, selected = best.value, best.user_attrs['fold_metrics'], 'optuna'
    else:
        params, iterations = dict(objective='regression'), baseline['iterations']
        cv_wape, cv_scores, selected = baseline['wape'], baseline['folds'], 'default_baseline'
    rounds = max(1, int(np.median(iterations)))
    result = dict(name=name, horizons=list(horizons), rows=len(gd), splits=splits,
                  parameters=params, n_estimators=rounds, selection=selected,
                  cv_wape=cv_wape, cv_folds=cv_scores,
                  default_cv_wape=baseline['wape'], completed_trials=len(complete))
    dump(group_dir/'best_params.json', result)
    return gd, result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', default='data/training_cleaned.csv')
    parser.add_argument('--output', default='outputs/lightgbm_sales_horizon_1_3')
    parser.add_argument('--trials', type=int, default=30,
                        help='Desired completed trials per horizon group')
    parser.add_argument('--timeout', type=int, default=1800,
                        help='Optuna budget in seconds per horizon group')
    parser.add_argument('--max-rounds', type=int, default=2500)
    parser.add_argument('--threads', type=int, default=8)
    parser.add_argument('--smoke', action='store_true')
    args = parser.parse_args()
    if args.trials < 1 or args.max_rounds < 1 or args.threads < 1:
        parser.error('trials, max-rounds, and threads must be positive')
    if args.smoke and Path(args.output).resolve() == Path('outputs/lightgbm_sales_horizon_1_3').resolve():
        parser.error('Smoke mode requires a separate --output directory')

    started = time.monotonic()
    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=True)
    source = Path(args.input)
    source_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    raw = pd.read_csv(source)
    if args.smoke:
        raw = raw.sample(frac=.03, random_state=SEED).sort_index()
    d, features = prepare(raw)
    manifest = dict(input=str(source.resolve()), input_sha256=source_hash, rows=len(d),
                    features=features, groups={k:list(v) for k,v in HORIZON_GROUPS.items()},
                    cutoffs=CUTOFFS, comparison_cutoff=TEST_CUTOFF, seed=SEED,
                    smoke=args.smoke, max_rounds=args.max_rounds, threads=args.threads)
    manifest_path = out/'run_manifest.json'
    if manifest_path.exists() and json.loads(manifest_path.read_text(encoding='utf-8')) != manifest:
        raise ValueError('Output belongs to another run configuration; choose another directory')
    dump(manifest_path, manifest)
    version, version_dir = begin_versioned_run(out)
    optuna.logging.set_verbosity(optuna.logging.WARNING)
    seed_params = json.loads(Path('outputs/lightgbm_sales/best_params.json').read_text(
        encoding='utf-8'))['parameters']

    group_results = {}
    comparison_parts = []
    root_groups = {}
    supported = d.loc[d['预测距离'].isin(
        [horizon for horizons in HORIZON_GROUPS.values() for horizon in horizons])]
    sample = supported.sample(n=min(1200, len(supported)), random_state=SEED)
    memory_predictions = np.empty(len(sample), dtype=float)
    for name, horizons in HORIZON_GROUPS.items():
        gd, tuned = tune_group(d, features, name, horizons, out, args, seed_params)
        group_dir = out/name
        publish_group_dir = version_dir/name
        publish_group_dir.mkdir(parents=True, exist_ok=False)
        train, compare = split_at(gd, TEST_CUTOFF)
        x, schema = encode(train, features)
        cx, _ = encode(compare, features, schema)
        eval_model = fit_model(tuned['parameters'], x, train[TARGET],
                               tuned['n_estimators'], args.threads)
        compare_pred = np.maximum(0, eval_model.predict(cx))
        eval_model.booster_.save_model(str(publish_group_dir/'evaluation_model.txt'))
        dump(publish_group_dir/'evaluation_metadata.json', dict(features=features,
             categories=schema, horizons=list(horizons), cutoff=TEST_CUTOFF))
        part = compare[[c for c in ['asin','自定义sku','站点','当前年月','目标月',
                                    '预测距离',TARGET] if c in compare]].copy()
        part['目标年月'] = [str(pd.Period(ordinal=int(v), freq='M')) for v in compare['_target']]
        part['预测月销量'] = compare_pred
        part['模型组'] = name
        comparison_parts.append(part)
        compare_metrics = metrics(compare[TARGET], compare_pred)

        full_x, full_schema = encode(gd, features)
        final_model = fit_model(tuned['parameters'], full_x, gd[TARGET],
                                tuned['n_estimators'], args.threads)
        final_model.booster_.save_model(str(publish_group_dir/'model.txt'))
        group_meta = dict(model_type='single_horizon_group', features=features,
                          categories=full_schema, horizons=list(horizons),
                          parameters=tuned['parameters'], n_estimators=tuned['n_estimators'],
                          rows=len(gd), seed=SEED, input_sha256=source_hash)
        dump(publish_group_dir/'metadata.json', group_meta)
        importance = pd.DataFrame(dict(feature=features,
            gain=final_model.booster_.feature_importance('gain'),
            split_count=final_model.booster_.feature_importance('split'))).sort_values(
                'gain', ascending=False)
        importance.to_csv(publish_group_dir/'feature_importance.csv', index=False,
                          encoding='utf-8-sig')
        sample_positions = np.flatnonzero(sample['预测距离'].isin(horizons).to_numpy())
        sample_x, _ = encode(sample.iloc[sample_positions], features, full_schema)
        memory_predictions[sample_positions] = np.maximum(0, final_model.predict(sample_x))
        group_results[name] = dict(**tuned, comparison=compare_metrics,
                                   comparison_train_rows=len(train),
                                   comparison_rows=len(compare))
        root_groups[name] = dict(horizons=list(horizons),
                                 path=f'versions/{version}/{name}')
        log(f'{name} comparison WAPE={percent(compare_metrics["wape"])}; full refit complete')

    predictions = pd.concat(comparison_parts).sort_index()
    predictions.to_csv(out/'comparison_predictions.csv', index=False, encoding='utf-8-sig')
    combined_metrics = metrics(predictions[TARGET], predictions['预测月销量'])
    breakdown = []
    for column in ['模型组', '预测距离', '站点']:
        for value, group in predictions.groupby(column, observed=True):
            breakdown.append(dict(group_by=column, group=str(value),
                                  **metrics(group[TARGET], group['预测月销量'])))
    pd.DataFrame(breakdown).to_csv(out/'comparison_group_metrics.csv', index=False,
                                   encoding='utf-8-sig')

    old = pd.read_csv('outputs/lightgbm_sales/test_predictions.csv')
    keys = ['asin','自定义sku','站点','当前年月','目标月','预测距离',TARGET]
    old = old[keys+['预测月销量']].rename(columns={'预测月销量':'单模型预测'})
    joined = predictions.merge(old, on=keys, how='left', validate='one_to_one')
    if joined['单模型预测'].isna().any() or len(joined) != len(predictions):
        raise ValueError('Cannot reconcile grouped comparison with single-model predictions')
    single_metrics = metrics(joined[TARGET], joined['单模型预测'])
    joined.to_csv(out/'comparison_with_single_model.csv', index=False, encoding='utf-8-sig')

    versions = {name:importlib.metadata.version(name) for name in
                ['lightgbm','optuna','pandas','numpy','scikit-learn','scipy']}
    root_meta = dict(model_type='horizon_grouped', model_version=version,
                     features=features, groups=root_groups,
                     input_sha256=source_hash, rows=len(supported), seed=SEED, versions=versions,
                     python=platform.python_version(),
                     prediction_postprocessing='route by horizon; clip lower bound to zero')
    staging_meta = dict(root_meta)
    staging_meta['groups'] = {name:dict(horizons=list(horizons), path=name)
                              for name,horizons in HORIZON_GROUPS.items()}
    dump(version_dir/'metadata.json', staging_meta)
    reloaded = predict_grouped(sample, version_dir)
    np.testing.assert_allclose(reloaded, memory_predictions, rtol=1e-12, atol=1e-12)
    if hashlib.sha256(source.read_bytes()).hexdigest() != source_hash:
        raise AssertionError('Input file changed during training')

    elapsed = time.monotonic()-started
    absolute_change, relative_change = metric_change(combined_metrics['wape'],
                                                     single_metrics['wape'])
    evaluation = dict(comparison_cutoff=TEST_CUTOFF,
        comparison_status='historical benchmark; architecture was chosen after viewing this period',
        grouped_model=combined_metrics, single_model=single_metrics,
        wape_absolute_change=absolute_change,
        wape_relative_change=relative_change,
        group_results=group_results, breakdown=breakdown)
    dump(out/'evaluation.json', evaluation)
    verification = dict(model_version=version, reload_rows=len(sample), reload_equal=True,
        input_unchanged=True, elapsed_seconds=elapsed,
        completed_at=time.strftime('%Y-%m-%d %H:%M:%S'))
    (out/'requirements-lock.txt').write_text(
        '\n'.join(f'{k}=={v}' for k,v in versions.items())+'\n', encoding='utf-8')

    lines = ['# 按预测距离拆分的 LightGBM 训练结果','',
        f'输入：{source}；原始数据 {len(d):,} 条；两个模型仅覆盖预测距离1～2和3。','',
        '## 时间回测与历史对比','',
        '|模型组|样本数|完成试验|回测WAPE|历史对比WAPE|历史对比偏差|树数|',
        '|---|---:|---:|---:|---:|---:|---:|']
    for name in HORIZON_GROUPS:
        item = group_results[name]
        lines.append(f'|{name}|{item["rows"]:,}|{item["completed_trials"]}|'
                     f'{item["cv_wape"]:.2%}|{percent(item["comparison"]["wape"])}|'
                     f'{percent(item["comparison"]["bias"])}|{item["n_estimators"]}|')
    lines += ['', '|方案|WAPE|MAE|RMSE|总量偏差|','|---|---:|---:|---:|---:|',
        f'|三组模型|{percent(combined_metrics["wape"])}|{combined_metrics["mae"]:.3f}|'
        f'{combined_metrics["rmse"]:.3f}|{percent(combined_metrics["bias"])}|',
        f'|原单模型|{percent(single_metrics["wape"])}|{single_metrics["mae"]:.3f}|'
        f'{single_metrics["rmse"]:.3f}|{percent(single_metrics["bias"])}|','',
        f'历史对比WAPE绝对变化：{signed_percent(evaluation["wape_absolute_change"])}；'
        f'相对变化：{signed_percent(evaluation["wape_relative_change"])}。','',
        '2026-02起点的数据已经用于诊断并促成此次架构选择，因此这里只作为历史对比，不能再称为未接触的独立测试。',
        '模型选择依据仍为2025-06、2025-08两个滚动回测起点。','',
        '## 交付','',
        '- 根目录metadata.json原子切换已核验的版本；versions目录保存三套模型，三个搜索目录保存参数与搜索记录。',
        '- comparison_predictions.csv保存三组模型的逐行历史对比预测。',
        '- comparison_with_single_model.csv提供与原单模型的逐行对照。',
        '- 预测入口会根据预测距离自动路由，并保持输入行顺序。',
        f'- 保存加载一致性核验：{len(sample)}行通过；输入文件哈希未改变。',
        f'- 总运行时间：{elapsed/60:.1f}分钟。','',
        '训练：`.venv-sales/Scripts/python train_sales_model_by_horizon.py`',
        '预测：`.venv-sales/Scripts/python predict_sales.py --model-dir outputs/lightgbm_sales_by_horizon --input 待预测.csv --output outputs/predictions.csv`']
    (out/'report.md').write_text('\n'.join(lines)+'\n', encoding='utf-8')
    dump_atomic(out/'metadata.json', root_meta)
    dump_atomic(out/'verification.json', verification)
    dump_atomic(out/'run_status.json', dict(status='complete', version=version,
        completed_at=verification['completed_at']))
    log(f'COMPLETE {out.resolve()} in {elapsed:.1f}s')


if __name__ == '__main__':
    main()
