"""Tune and train an XGBoost model for sales horizons 1 through 3."""
import argparse
import hashlib
import importlib.metadata
import json
import platform
import time
from pathlib import Path

import numpy as np
import optuna
import pandas as pd
import xgboost as xgb

from sales_model import TARGET, metrics, prepare, split_at
from train_sales_model import CUTOFFS, SEED, TEST_CUTOFF, dump, log, percent
from xgboost_sales_model import encode_xgboost, predict_xgboost


def fit_xgboost(params, x, y, rounds, threads, valid=None):
    options = dict(params)
    options.update(n_estimators=rounds, random_state=SEED, n_jobs=threads,
                   tree_method='hist', eval_metric='mae')
    if valid is not None:
        options['early_stopping_rounds'] = 100
    model = xgb.XGBRegressor(**options)
    fit_options = ({'eval_set': [valid], 'verbose': False}
                   if valid is not None else {})
    model.fit(x, y, **fit_options)
    return model


def sample_params(trial):
    objective = trial.suggest_categorical(
        'objective', ['reg:squarederror', 'reg:absoluteerror', 'reg:tweedie'])
    params = dict(
        objective=objective,
        learning_rate=trial.suggest_float('learning_rate', .02, .12, log=True),
        max_depth=trial.suggest_int('max_depth', 3, 10),
        min_child_weight=trial.suggest_float('min_child_weight', 1, 100, log=True),
        subsample=trial.suggest_float('subsample', .65, 1),
        colsample_bytree=trial.suggest_float('colsample_bytree', .65, 1),
        reg_alpha=trial.suggest_float('reg_alpha', 1e-4, 20, log=True),
        reg_lambda=trial.suggest_float('reg_lambda', 1e-4, 50, log=True),
        gamma=trial.suggest_float('gamma', 1e-4, 10, log=True),
    )
    if objective == 'reg:tweedie':
        params['tweedie_variance_power'] = trial.suggest_float(
            'tweedie_variance_power', 1.1, 1.9)
    return params


def comparison_with_lightgbm(predictions, lightgbm_dir):
    source = Path(lightgbm_dir) / 'test_predictions.csv'
    baseline = pd.read_csv(source)
    keys = ['asin', '自定义sku', '当前年月', '目标月', '预测距离', '站点', TARGET]
    keys = [column for column in keys if column in predictions and column in baseline]
    baseline = baseline[keys + ['预测月销量']].rename(
        columns={'预测月销量': 'LightGBM预测'})
    joined = predictions.merge(baseline, on=keys, how='left', validate='one_to_one')
    if len(joined) != len(predictions) or joined['LightGBM预测'].isna().any():
        raise ValueError('Cannot align XGBoost test rows with LightGBM predictions')
    return joined


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', default='data/training_cleaned.csv')
    parser.add_argument('--output', default='outputs/xgboost_sales_unified_1_3')
    parser.add_argument('--lightgbm-dir', default='outputs/lightgbm_sales_unified_1_3')
    parser.add_argument('--trials', type=int, default=20)
    parser.add_argument('--timeout', type=int, default=2700)
    parser.add_argument('--max-rounds', type=int, default=2000)
    parser.add_argument('--threads', type=int, default=8)
    parser.add_argument('--smoke', action='store_true')
    args = parser.parse_args()
    if min(args.trials, args.max_rounds, args.threads) < 1:
        parser.error('trials, max-rounds, and threads must be positive')
    if args.smoke and Path(args.output).resolve() == Path(
            'outputs/xgboost_sales_unified_1_3').resolve():
        parser.error('Smoke mode requires a separate --output directory')

    started = time.monotonic()
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    source = Path(args.input)
    source_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    raw = pd.read_csv(source)
    if args.smoke:
        raw = raw.sample(frac=.03, random_state=SEED).sort_index()
    data, features = prepare(raw)
    data = data.loc[data['预测距离'].isin([1, 2, 3])].copy()
    log(f'Loaded {len(data):,} rows, {len(features)} features')

    manifest = dict(input=str(source.resolve()), input_sha256=source_hash,
                    rows=len(data), features=features, seed=SEED,
                    cutoffs=CUTOFFS, test_cutoff=TEST_CUTOFF,
                    trials=args.trials, max_rounds=args.max_rounds,
                    threads=args.threads, smoke=args.smoke,
                    lightgbm_dir=str(Path(args.lightgbm_dir).resolve()))
    manifest_path = output / 'run_manifest.json'
    if (manifest_path.exists() and
            json.loads(manifest_path.read_text(encoding='utf-8')) != manifest):
        raise ValueError('Output belongs to another run configuration')
    dump(manifest_path, manifest)

    folds = []
    split_report = []
    for cutoff in CUTOFFS:
        train, valid = split_at(data, cutoff)
        if train.empty or valid.empty or valid[TARGET].sum() == 0:
            raise ValueError(f'Invalid temporal fold: {cutoff}')
        if valid['_target'].max() > pd.Period(TEST_CUTOFF, freq='M').ordinal:
            raise ValueError('Tuning labels overlap independent test period')
        train_x, schema = encode_xgboost(train, features)
        valid_x, _ = encode_xgboost(valid, features, schema)
        folds.append((train_x, train[TARGET], valid_x, valid[TARGET]))
        split_report.append(dict(cutoff=cutoff, train_rows=len(train),
                                 validation_rows=len(valid)))
    dump(output / 'data_report.json', dict(
        rows=len(data), columns=list(raw), splits=split_report,
        zero_label_fraction=float(data[TARGET].eq(0).mean()),
        label_summary=data[TARGET].describe(
            percentiles=[.5, .9, .95, .99]).to_dict()))

    def evaluate(params):
        fold_metrics = []
        iterations = []
        absolute_error = actual = 0.0
        for train_x, train_y, valid_x, valid_y in folds:
            model = fit_xgboost(params, train_x, train_y, args.max_rounds,
                                args.threads, (valid_x, valid_y))
            prediction = np.maximum(0, model.predict(valid_x))
            score = metrics(valid_y, prediction)
            fold_metrics.append(score)
            absolute_error += score['mae'] * score['n']
            actual += score['actual_total']
            iterations.append(int(model.best_iteration) + 1)
        return absolute_error / actual, iterations, fold_metrics

    optuna.logging.set_verbosity(optuna.logging.WARNING)
    study = optuna.create_study(
        study_name='xgboost_sales', direction='minimize',
        storage='sqlite:///' + (output / 'search.sqlite3').resolve().as_posix(),
        load_if_exists=True, sampler=optuna.samplers.TPESampler(seed=SEED))
    if not study.trials:
        for objective in ['reg:squarederror', 'reg:absoluteerror', 'reg:tweedie']:
            seed = dict(objective=objective, learning_rate=.05, max_depth=6,
                        min_child_weight=10., subsample=.9, colsample_bytree=.9,
                        reg_alpha=.1, reg_lambda=1., gamma=.01)
            if objective == 'reg:tweedie':
                seed['tweedie_variance_power'] = 1.5
            study.enqueue_trial(seed)

    def objective(trial):
        tick = time.monotonic()
        value, iterations, scores = evaluate(sample_params(trial))
        trial.set_user_attr('iterations', iterations)
        trial.set_user_attr('fold_metrics', scores)
        trial.set_user_attr('seconds', time.monotonic() - tick)
        log(f'Trial {trial.number + 1}: WAPE={value:.4f}; trees={iterations}; '
            f'{time.monotonic() - tick:.1f}s')
        return value

    def checkpoint(current_study, _trial):
        current_study.trials_dataframe().to_csv(
            output / 'search_trials.csv', index=False, encoding='utf-8-sig')

    completed = sum(trial.state == optuna.trial.TrialState.COMPLETE
                    for trial in study.trials)
    if completed < args.trials:
        study.optimize(objective, n_trials=args.trials - completed,
                       timeout=args.timeout, callbacks=[checkpoint])
    complete = [trial for trial in study.trials
                if trial.state == optuna.trial.TrialState.COMPLETE]
    if not complete:
        raise RuntimeError('No XGBoost tuning trial completed')
    best = study.best_trial
    params = best.params
    rounds = max(1, int(np.median(best.user_attrs['iterations'])))
    dump(output / 'best_params.json', dict(
        parameters=params, n_estimators=rounds, cv_wape=best.value,
        cv_folds=best.user_attrs['fold_metrics'], completed_trials=len(complete)))
    log(f'Selected trial {best.number + 1}, WAPE={best.value:.4f}, trees={rounds}')

    train, test = split_at(data, TEST_CUTOFF)
    train_x, schema = encode_xgboost(train, features)
    test_x, _ = encode_xgboost(test, features, schema)
    evaluation_model = fit_xgboost(params, train_x, train[TARGET], rounds,
                                   args.threads)
    test_prediction = np.maximum(0, evaluation_model.predict(test_x))
    evaluation_model.save_model(output / 'evaluation_model.json')
    dump(output / 'evaluation_metadata.json', dict(
        features=features, categories=schema, cutoff=TEST_CUTOFF,
        supported_horizons=[1, 2, 3]))
    xgb_metrics = metrics(test[TARGET], test_prediction)

    prediction_columns = [column for column in
        ['asin', '自定义sku', '当前年月', '目标月', '预测距离', '站点', TARGET]
        if column in test]
    predictions = test[prediction_columns].copy()
    predictions['目标年月'] = [
        str(pd.Period(ordinal=int(value), freq='M')) for value in test['_target']]
    predictions['预测月销量'] = test_prediction
    predictions.to_csv(output / 'test_predictions.csv', index=False,
                       encoding='utf-8-sig')

    groups = []
    for column in ['预测距离', '站点']:
        for value, group in predictions.groupby(column, observed=True):
            groups.append(dict(group_by=column, group=str(value),
                               **metrics(group[TARGET], group['预测月销量'])))
    pd.DataFrame(groups).to_csv(output / 'test_group_metrics.csv', index=False,
                                encoding='utf-8-sig')

    joined = comparison_with_lightgbm(predictions, args.lightgbm_dir)
    lightgbm_metrics = metrics(joined[TARGET], joined['LightGBM预测'])
    joined.to_csv(output / 'comparison_predictions.csv', index=False,
                  encoding='utf-8-sig')
    comparison = dict(
        metric='WAPE (lower is better)', test_cutoff=TEST_CUTOFF,
        identical_test_rows=len(joined), xgboost=xgb_metrics,
        lightgbm=lightgbm_metrics,
        xgboost_minus_lightgbm_wape=xgb_metrics['wape'] - lightgbm_metrics['wape'],
        xgboost_relative_wape_change=xgb_metrics['wape'] / lightgbm_metrics['wape'] - 1)
    dump(output / 'comparison.json', comparison)
    dump(output / 'evaluation.json', dict(
        test_cutoff=TEST_CUTOFF, train_rows=len(train), test_rows=len(test),
        model=xgb_metrics, groups=groups, cv_wape=best.value,
        completed_trials=len(complete), rounds=rounds))

    full_x, full_schema = encode_xgboost(data, features)
    final_model = fit_xgboost(params, full_x, data[TARGET], rounds, args.threads)
    final_model.save_model(output / 'model.json')
    versions = {name: importlib.metadata.version(name) for name in
                ['xgboost', 'optuna', 'pandas', 'numpy', 'scikit-learn', 'scipy']}
    metadata = dict(
        model_type='xgboost_unified_horizon', features=features,
        categories=full_schema, parameters=params, n_estimators=rounds,
        supported_horizons=[1, 2, 3], rows=len(data), seed=SEED,
        input_sha256=source_hash, versions=versions,
        python=platform.python_version(),
        trained_through_target=str(pd.Period(
            ordinal=int(data['_target'].max()), freq='M')),
        prediction_postprocessing='clip lower bound to zero; retain decimals')
    dump(output / 'metadata.json', metadata)
    sample = data.sample(n=min(1000, len(data)), random_state=SEED)
    before = np.maximum(0, final_model.predict(
        encode_xgboost(sample, features, full_schema)[0]))
    after = predict_xgboost(sample, output)
    np.testing.assert_allclose(before, after, rtol=1e-6, atol=1e-6)
    if hashlib.sha256(source.read_bytes()).hexdigest() != source_hash:
        raise ValueError('Input changed during training')
    importance = pd.DataFrame({
        'feature': features, 'importance': final_model.feature_importances_})
    importance.sort_values('importance', ascending=False).to_csv(
        output / 'feature_importance.csv', index=False, encoding='utf-8-sig')
    (output / 'requirements-lock.txt').write_text(
        '\n'.join(f'{name}=={version}' for name, version in versions.items()) + '\n',
        encoding='utf-8')

    elapsed = time.monotonic() - started
    winner = ('XGBoost' if xgb_metrics['wape'] < lightgbm_metrics['wape']
              else 'LightGBM')
    lines = [
        '# XGBoost 与 LightGBM 销量预测对比', '',
        f'输入：{source}；仅使用预测距离 1～3，共 {len(data):,} 条样本。',
        f'调参使用起点 {"、".join(CUTOFFS)}；独立测试起点 {TEST_CUTOFF}，'
        f'两模型严格对齐 {len(joined):,} 条测试记录。', '',
        '|模型|WAPE|MAE|RMSE|总量偏差|', '|---|---:|---:|---:|---:|',
        f'|XGBoost|{percent(xgb_metrics["wape"])}|{xgb_metrics["mae"]:.3f}|'
        f'{xgb_metrics["rmse"]:.3f}|{percent(xgb_metrics["bias"])}|',
        f'|LightGBM|{percent(lightgbm_metrics["wape"])}|'
        f'{lightgbm_metrics["mae"]:.3f}|{lightgbm_metrics["rmse"]:.3f}|'
        f'{percent(lightgbm_metrics["bias"])}|', '',
        f'本次独立测试 WAPE 更低的模型是 **{winner}**。XGBoost 相对 LightGBM 的 '
        f'WAPE 变化为 {comparison["xgboost_relative_wape_change"]:+.2%}。', '',
        f'XGBoost 完成 {len(complete)} 个候选，回测 WAPE {best.value:.2%}，'
        f'固定树数 {rounds}。',
        '测试集未参与调参、早停或树数选择；预测统一截断至非负。',
        '逐距离和站点结果见 test_group_metrics.csv，逐条对齐结果见 '
        'comparison_predictions.csv。', '',
        f'完整训练耗时：{elapsed / 60:.1f} 分钟。',
        '预测命令：`.venv-sales/Scripts/python predict_sales.py '
        '--model-dir outputs/xgboost_sales_unified_1_3 --input 待预测.csv '
        '--output outputs/xgboost_predictions.csv`']
    (output / 'report.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    dump(output / 'verification.json', dict(
        reload_rows=len(sample), reload_equal=True, input_unchanged=True,
        lightgbm_rows_aligned=len(joined), elapsed_seconds=elapsed,
        completed_at=time.strftime('%Y-%m-%d %H:%M:%S')))
    log(f'COMPLETE {output.resolve()} in {elapsed:.1f}s')


if __name__ == '__main__':
    main()
