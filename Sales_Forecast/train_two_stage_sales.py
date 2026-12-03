"""Train a two-stage sales forecast for horizons 1-3."""
import argparse
import hashlib
import json
import time
from pathlib import Path

import lightgbm as lgb
import numpy as np
import optuna
import pandas as pd
from sklearn.metrics import brier_score_loss, roc_auc_score

from sales_model import TARGET, encode, metrics, predict_two_stage, prepare, split_at
from train_sales_model import CUTOFFS, TEST_CUTOFF, SEED, dump, filter_training_horizons, log, percent


def positive_training_rows(frame):
    return frame.loc[frame[TARGET] > 0].copy()


def combine_predictions(probability, conditional_sales):
    probability = np.clip(np.asarray(probability, dtype=float), 0, 1)
    conditional_sales = np.maximum(0, np.asarray(conditional_sales, dtype=float))
    if probability.shape != conditional_sales.shape or not np.isfinite(probability).all() or not np.isfinite(conditional_sales).all():
        raise ValueError('Invalid two-stage predictions')
    return probability * conditional_sales


def fit_pair(frame, features, classifier_params, regression_params,
             classifier_rounds, regression_rounds, threads):
    positive = positive_training_rows(frame)
    if positive.empty or len(positive) == len(frame):
        raise ValueError('Two-stage training requires both zero and positive labels')
    common = dict(random_state=SEED, n_jobs=threads, verbosity=-1,
                  deterministic=True, force_col_wise=True)
    classifier = lgb.LGBMClassifier(**common, **classifier_params,
                                    n_estimators=classifier_rounds, objective='binary')
    regressor = lgb.LGBMRegressor(**common, **regression_params,
                                  n_estimators=regression_rounds, objective='regression')
    classifier.fit(frame[features], frame[TARGET].gt(0).astype(int))
    regressor.fit(positive[features], positive[TARGET])
    return classifier, regressor, {'rows': len(frame), 'positive_rows': len(positive)}


def predict_pair(classifier, regressor, x):
    probability = classifier.predict_proba(x)[:, 1]
    conditional = regressor.predict(x)
    return combine_predictions(probability, conditional), probability, np.maximum(0, conditional)


def encoded_training(frame, features, schema=None):
    x, schema = encode(frame, features, schema)
    x[TARGET] = frame[TARGET].to_numpy()
    return x, schema


def classification_metrics(actual, probability):
    actual = np.asarray(actual, dtype=bool)
    probability = np.clip(np.asarray(probability, dtype=float), 0, 1)
    return dict(brier=float(brier_score_loss(actual, probability)),
                auc=float(roc_auc_score(actual, probability)) if len(np.unique(actual)) == 2 else None,
                actual_positive_rate=float(actual.mean()), mean_probability=float(probability.mean()))


def compare_with_baseline(new, old, keys):
    joined = new.merge(old[keys+['预测月销量']], on=keys, how='outer',
                       validate='one_to_one', indicator=True,
                       suffixes=('_two_stage', '_unified'))
    if len(joined) != len(new) or not joined['_merge'].eq('both').all():
        raise ValueError('Comparison models must use the same rows')
    return joined.drop(columns='_merge')


def diagnostic_metrics(frame):
    positive = frame[TARGET].gt(0)
    zero = ~positive
    true_positive = frame['有销量概率'].ge(.5) & positive
    actual_positive = int(positive.sum())
    predicted_positive = int(frame['有销量概率'].ge(.5).sum())
    return dict(zero_actual_mean_prediction=float(frame.loc[zero, '预测月销量'].mean()) if zero.any() else None,
                positive_recall=float(true_positive.sum()/actual_positive) if actual_positive else None,
                positive_precision=float(true_positive.sum()/predicted_positive) if predicted_positive else None,
                conditional_positive_mae=float((frame.loc[positive, '有销量时预测销量']-
                                                frame.loc[positive, TARGET]).abs().mean()) if positive.any() else None)


def sample_params(trial, prefix):
    return dict(learning_rate=trial.suggest_float(prefix+'learning_rate', .025, .1, log=True),
                num_leaves=trial.suggest_int(prefix+'num_leaves', 15, 95),
                max_depth=trial.suggest_categorical(prefix+'max_depth', [-1, 5, 8, 10]),
                min_child_samples=trial.suggest_int(prefix+'min_child_samples', 100, 1000, log=True),
                colsample_bytree=trial.suggest_float(prefix+'colsample_bytree', .7, 1.0),
                reg_lambda=trial.suggest_float(prefix+'reg_lambda', .001, 10, log=True))


def evaluate_candidate(folds, features, classifier_params, regression_params,
                       classifier_rounds, regression_rounds, threads):
    absolute_error = actual_total = 0.0
    reports = []
    for train, valid, valid_x in folds:
        classifier, regressor, _ = fit_pair(train, features, classifier_params,
                                           regression_params, classifier_rounds,
                                           regression_rounds, threads)
        pred, probability, _ = predict_pair(classifier, regressor, valid_x)
        report = metrics(valid[TARGET], pred)
        report['classification'] = classification_metrics(valid[TARGET].gt(0), probability)
        reports.append(report)
        absolute_error += report['mae'] * report['n']
        actual_total += report['actual_total']
    if actual_total == 0:
        raise ValueError('Cannot optimize WAPE with zero actual sales')
    return absolute_error / actual_total, reports


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', default='data/training_cleaned.csv')
    parser.add_argument('--output', default='outputs/lightgbm_sales_two_stage_1_3_v2')
    parser.add_argument('--trials', type=int, default=20)
    parser.add_argument('--max-rounds', type=int, default=800)
    parser.add_argument('--threads', type=int, default=8)
    parser.add_argument('--smoke', action='store_true')
    args = parser.parse_args()
    if min(args.trials, args.max_rounds, args.threads) < 1:
        parser.error('trials, max-rounds, and threads must be positive')
    if args.smoke and Path(args.output).resolve() == Path('outputs/lightgbm_sales_two_stage_1_3_v2').resolve():
        parser.error('Smoke mode requires a separate output directory')

    started = time.monotonic()
    source = Path(args.input)
    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=True)
    source_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    raw = pd.read_csv(source)
    if args.smoke:
        raw = raw.sample(frac=.03, random_state=SEED).sort_index()
    data, features = prepare(raw)
    data = filter_training_horizons(data, 3)
    manifest = dict(input=str(source.resolve()), sha256=source_hash, rows=len(data),
                    features=features, cutoffs=CUTOFFS, comparison_cutoff=TEST_CUTOFF,
                    trials=args.trials, max_rounds=args.max_rounds,
                    threads=args.threads, smoke=args.smoke, seed=SEED)
    manifest_path = out/'run_manifest.json'
    if manifest_path.exists() and json.loads(manifest_path.read_text(encoding='utf-8')) != manifest:
        raise ValueError('Output belongs to a different run configuration')
    dump(manifest_path, manifest)
    log(f'Loaded {len(data):,} rows for two-stage training')

    folds = []
    split_report = []
    for cutoff in CUTOFFS:
        train, valid = split_at(data, cutoff)
        if train.empty or valid.empty or valid['_target'].max() > pd.Period(TEST_CUTOFF, freq='M').ordinal:
            raise ValueError(f'Invalid temporal fold: {cutoff}')
        encoded, schema = encoded_training(train, features)
        valid_x, _ = encode(valid, features, schema)
        folds.append((encoded, valid, valid_x))
        split_report.append(dict(cutoff=cutoff, train_rows=len(train), positive_train_rows=int(train[TARGET].gt(0).sum()),
                                 validation_rows=len(valid), max_train_target=str(pd.Period(ordinal=int(train['_target'].max()), freq='M'))))
    dump(out/'data_report.json', dict(rows=len(data), positive_rows=int(data[TARGET].gt(0).sum()), splits=split_report))

    default_params = dict(learning_rate=.05, num_leaves=31, max_depth=-1,
                          min_child_samples=200, colsample_bytree=.9, reg_lambda=1.)
    default_rounds = min(400, args.max_rounds)
    baseline_wape, baseline_folds = evaluate_candidate(
        folds, features, default_params, default_params,
        default_rounds, default_rounds, args.threads)
    log(f'Default two-stage CV WAPE={baseline_wape:.4f}')
    optuna.logging.set_verbosity(optuna.logging.WARNING)
    study = optuna.create_study(direction='minimize', sampler=optuna.samplers.TPESampler(seed=SEED))

    def objective(trial):
        classifier_params = sample_params(trial, 'classifier_')
        regression_params = sample_params(trial, 'regression_')
        classifier_rounds = trial.suggest_int('classifier_rounds', min(100, args.max_rounds), args.max_rounds, step=100) if args.max_rounds >= 100 else args.max_rounds
        regression_rounds = trial.suggest_int('regression_rounds', min(100, args.max_rounds), args.max_rounds, step=100) if args.max_rounds >= 100 else args.max_rounds
        score, reports = evaluate_candidate(folds, features, classifier_params,
                                             regression_params, classifier_rounds,
                                             regression_rounds, args.threads)
        trial.set_user_attr('folds', reports)
        log(f'Trial {trial.number+1}: WAPE={score:.4f}, rounds={classifier_rounds}/{regression_rounds}')
        return score

    study.optimize(objective, n_trials=args.trials)
    if study.best_value < baseline_wape:
        selected = 'optuna'
        selected_params = study.best_trial.params
        classifier_rounds = selected_params['classifier_rounds'] if args.max_rounds >= 100 else args.max_rounds
        regression_rounds = selected_params['regression_rounds'] if args.max_rounds >= 100 else args.max_rounds
        classifier_params = {k.removeprefix('classifier_'):v for k,v in selected_params.items()
                             if k.startswith('classifier_') and k != 'classifier_rounds'}
        regression_params = {k.removeprefix('regression_'):v for k,v in selected_params.items()
                             if k.startswith('regression_') and k != 'regression_rounds'}
        cv_wape = study.best_value
        cv_folds = study.best_trial.user_attrs['folds']
    else:
        selected = 'default_baseline'
        classifier_params = regression_params = default_params
        classifier_rounds = regression_rounds = default_rounds
        cv_wape, cv_folds = baseline_wape, baseline_folds
    dump(out/'best_params.json', dict(selection=selected,
                                      classifier_parameters=classifier_params,
                                      regression_parameters=regression_params,
                                      classifier_rounds=classifier_rounds,
                                      regression_rounds=regression_rounds,
                                      cv_wape=cv_wape, cv_folds=cv_folds, baseline_wape=baseline_wape,
                                      completed_trials=len(study.trials)))
    study.trials_dataframe().to_csv(out/'search_trials.csv', index=False, encoding='utf-8-sig')

    train, compare = split_at(data, TEST_CUTOFF)
    train_encoded, schema = encoded_training(train, features)
    compare_x, _ = encode(compare, features, schema)
    classifier, regressor, counts = fit_pair(train_encoded, features, classifier_params,
                                             regression_params, classifier_rounds,
                                             regression_rounds, args.threads)
    pred, probability, conditional = predict_pair(classifier, regressor, compare_x)
    comparison = compare[[c for c in ['asin', '自定义sku', '站点', '当前年月', '目标月', '预测距离',
                                      '近一月销量', TARGET] if c in compare]].copy()
    comparison['目标年月'] = [str(pd.Period(ordinal=int(v), freq='M')) for v in compare['_target']]
    comparison['有销量概率'] = probability
    comparison['有销量时预测销量'] = conditional
    comparison['预测月销量'] = pred
    comparison.to_csv(out/'comparison_predictions.csv', index=False, encoding='utf-8-sig')
    comparison_metrics = metrics(compare[TARGET], pred)
    groups = []
    baseline = pd.read_csv('outputs/lightgbm_sales_unified_1_3/test_predictions.csv')
    keys = ['asin', '自定义sku', '站点', '当前年月', '目标月', '预测距离', TARGET]
    if args.smoke:
        baseline = baseline.merge(comparison[keys], on=keys, how='inner',
                                  validate='one_to_one')
    joined = compare_with_baseline(comparison, baseline, keys)
    old_metrics = metrics(joined[TARGET], joined['预测月销量_unified'])
    for horizon, group in joined.groupby('预测距离'):
        groups.append(dict(horizon=int(horizon),
                           two_stage=metrics(group[TARGET], group['预测月销量_two_stage']),
                           unified=metrics(group[TARGET], group['预测月销量_unified'])))
    history = pd.to_numeric(joined['近一月销量'], errors='coerce')
    bands = np.select([history.isna(), history.eq(0), history.le(20), history.le(100)],
                      ['缺失', '0', '1-20', '21-100'], default='>100')
    joined['历史销量区间'] = bands
    history_groups = []
    for band, group in joined.groupby('历史销量区间'):
        history_groups.append(dict(band=band, rows=len(group),
                                   two_stage=metrics(group[TARGET], group['预测月销量_two_stage']),
                                   unified=metrics(group[TARGET], group['预测月销量_unified'])))
    diagnostics = diagnostic_metrics(comparison)
    probability_bins = pd.cut(comparison['有销量概率'], bins=[0, .2, .4, .6, .8, 1],
                              include_lowest=True)
    calibration = [dict(probability_range=str(bucket), rows=len(group),
                        mean_probability=float(group['有销量概率'].mean()),
                        actual_positive_rate=float(group[TARGET].gt(0).mean()))
                   for bucket, group in comparison.groupby(probability_bins, observed=True)]
    joined.to_csv(out/'comparison_with_unified.csv', index=False, encoding='utf-8-sig')

    full_encoded, full_schema = encoded_training(data, features)
    final_classifier, final_regressor, final_counts = fit_pair(
        full_encoded, features, classifier_params, regression_params,
        classifier_rounds, regression_rounds, args.threads)
    final_classifier.booster_.save_model(str(out/'classifier.txt'))
    final_regressor.booster_.save_model(str(out/'positive_regressor.txt'))
    metadata = dict(model_type='two_stage', supported_horizons=[1, 2, 3], features=features,
                    categories=full_schema, classifier_parameters=classifier_params,
                    regression_parameters=regression_params,
                    classifier_rounds=classifier_rounds, regression_rounds=regression_rounds,
                    rows=len(data), positive_rows=final_counts['positive_rows'],
                    input_sha256=source_hash, seed=SEED)
    dump(out/'metadata.json', metadata)
    sample = data.sample(n=min(1000, len(data)), random_state=SEED)
    sample_x, _ = encode(sample, features, full_schema)
    in_memory, _, _ = predict_pair(final_classifier, final_regressor, sample_x)
    reloaded = predict_two_stage(sample, out)
    np.testing.assert_allclose(in_memory, reloaded, rtol=1e-12, atol=1e-12)
    if hashlib.sha256(source.read_bytes()).hexdigest() != source_hash:
        raise AssertionError('Input changed during training')

    evaluation = dict(comparison_status='historical benchmark; architecture chosen after viewing this period',
                      cutoff=TEST_CUTOFF, train_rows=counts['rows'], positive_train_rows=counts['positive_rows'],
                      comparison_rows=len(compare), two_stage=comparison_metrics,
                      unified=old_metrics, by_horizon=groups, by_historical_sales=history_groups,
                      classification=classification_metrics(compare[TARGET].gt(0), probability),
                      calibration=calibration, **diagnostics,
                      cv_wape=cv_wape, selected=selected, completed_trials=len(study.trials))
    dump(out/'evaluation.json', evaluation)
    report = ['# 两阶段销量模型历史对比', '',
              f'训练样本 {len(data):,}，其中正销量 {final_counts["positive_rows"]:,}。',
              f'回测 WAPE {percent(cv_wape)}；历史对比 WAPE {percent(comparison_metrics["wape"])}；现有统一模型 {percent(old_metrics["wape"])}。',
              f'历史对比总量偏差 {percent(comparison_metrics["bias"])}；零销量样本平均预测 '
              f'{diagnostics["zero_actual_mean_prediction"] if diagnostics["zero_actual_mean_prediction"] is not None else "不适用"}。',
              '', '|预测距离|两阶段 WAPE|原统一模型 WAPE|总量偏差|', '|---:|---:|---:|---:|']
    for group in groups:
        model_metrics = group['two_stage']
        old_group_metrics = group['unified']
        report.append(f'|{group["horizon"]}|{percent(model_metrics["wape"])}|'
                      f'{percent(old_group_metrics["wape"])}|{percent(model_metrics["bias"])}|')
    report += ['', '2026-02 起点已被用于此前架构选择，本结果只作历史对比，不是全新独立测试。',
               '如果两阶段未改善，不替换现有默认预测模型。']
    (out/'report.md').write_text('\n'.join(report)+'\n', encoding='utf-8')
    dump(out/'verification.json', dict(reload_rows=len(sample), reload_equal=True,
                                        input_unchanged=True, elapsed_seconds=time.monotonic()-started,
                                        completed_at=time.strftime('%Y-%m-%d %H:%M:%S')))
    log(f'COMPLETE {out.resolve()}; historical WAPE={percent(comparison_metrics["wape"])}')


if __name__ == '__main__':
    main()
