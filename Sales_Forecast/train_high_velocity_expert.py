"""Train and evaluate a soft-gated high-velocity sales expert for horizons 1-3."""

import argparse
import hashlib
import importlib.metadata
import json
import platform
import time
from pathlib import Path

import lightgbm as lgb
import numpy as np
import pandas as pd
from sklearn.metrics import brier_score_loss, roc_auc_score

from high_velocity_expert import (blend_predictions, business_metrics,
                                  predict_high_velocity_expert, select_blend)
from historical_features import EXTRA_FEATURES
from sales_model import TARGET, encode, metrics, prepare
from train_sales_model import SEED, dump, filter_training_horizons, log, percent

CV_ORIGINS = ('2025-06', '2025-08', '2025-11', '2026-02')
HOLDOUT = '2026-05'


def target_weights(labels):
    values = pd.to_numeric(labels, errors='raise').to_numpy()
    return np.where(values <= 20, 1.0, np.where(values <= 100, 2.0, 3.0))


def gate_labels(labels):
    return pd.to_numeric(labels, errors='raise').gt(20).astype(int).to_numpy()


def strict_split(frame, origin):
    ordinal = pd.Period(origin, freq='M').ordinal
    return (frame.loc[frame['_target'] < ordinal].copy(),
            frame.loc[frame['_current'] == ordinal].copy())


def fit_models(frame, features, params, threads):
    common = dict(random_state=SEED, n_jobs=threads, verbosity=-1,
                  deterministic=True, force_col_wise=True)
    regression_params = dict(params)
    regression_params.update(common)
    base = lgb.LGBMRegressor(**regression_params)
    expert = lgb.LGBMRegressor(**regression_params)
    labels = gate_labels(frame[TARGET])
    positives = int(labels.sum())
    negatives = len(labels) - positives
    if positives == 0 or negatives == 0:
        raise ValueError('Gate training requires both high and ordinary sales rows')
    gate_params = {key: value for key, value in params.items()
                   if key not in {'objective', 'tweedie_variance_power', 'metric'}}
    gate_params.update(common)
    gate_params.update(objective='binary', metric='binary_logloss',
                       scale_pos_weight=negatives / positives)
    gate = lgb.LGBMClassifier(**gate_params)
    base.fit(frame[features], frame[TARGET])
    expert.fit(frame[features], frame[TARGET],
               sample_weight=target_weights(frame[TARGET]))
    gate.fit(frame[features], labels)
    return {'base': base, 'expert': expert, 'gate': gate}


def model_predictions(models, x):
    return {
        'base_prediction': np.maximum(0, models['base'].predict(x)),
        'expert_prediction': np.maximum(0, models['expert'].predict(x)),
        'gate_probability': np.clip(models['gate'].predict_proba(x)[:, 1], 0, 1),
    }


def gate_metrics(actual, probability):
    labels = gate_labels(actual)
    probability = np.clip(np.asarray(probability, dtype=float), 0, 1)
    return dict(
        brier=float(brier_score_loss(labels, probability)),
        auc=float(roc_auc_score(labels, probability))
        if len(np.unique(labels)) == 2 else None,
        actual_high_rate=float(labels.mean()),
        mean_probability=float(probability.mean()))


def official_params(path, threads, smoke=False):
    metadata = json.loads(Path(path).read_text(encoding='utf-8'))
    params = dict(metadata['parameters'])
    if params.get('objective') != 'tweedie':
        raise ValueError('Official model metadata does not use Tweedie')
    params.update(n_estimators=int(metadata['n_estimators']), n_jobs=threads,
                  random_state=SEED, verbosity=-1, deterministic=True,
                  force_col_wise=True, subsample_freq=1, metric='None')
    if smoke:
        params['n_estimators'] = min(60, params['n_estimators'])
    return params


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', default='outputs/feature_training_1_3_20260922/training.csv')
    parser.add_argument('--metadata', default='outputs/lightgbm_sales_unified_1_3/metadata.json')
    parser.add_argument('--output', default='outputs/high_velocity_expert_1_3_20260928')
    parser.add_argument('--threads', type=int, default=8)
    parser.add_argument('--smoke', action='store_true')
    args = parser.parse_args()
    if args.threads < 1:
        parser.error('threads must be positive')
    output = Path(args.output)
    if output.exists() and any(output.iterdir()):
        raise ValueError('Output directory is not empty; choose a new versioned path')

    started = time.monotonic()
    source = Path(args.input)
    source_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    raw = pd.read_csv(source, dtype={'asin': str, '自定义sku': str})
    if args.smoke:
        raw = raw.sample(frac=.03, random_state=SEED).sort_index()
    data, all_features = prepare(raw)
    data = filter_training_horizons(data, 3)
    features = [feature for feature in all_features
                if feature not in set(EXTRA_FEATURES.values())]
    params = official_params(args.metadata, args.threads, args.smoke)
    log(f'Loaded {len(data):,} rows and {len(features)} as-of features')

    rows = []
    fold_reports = {}
    for origin in (*CV_ORIGINS, HOLDOUT):
        train, valid = strict_split(data, origin)
        if (train.empty or valid.empty or
                train['_target'].max() >= pd.Period(origin, freq='M').ordinal):
            raise ValueError(f'Invalid temporal split: {origin}')
        train_x, schema = encode(train, features)
        valid_x, _ = encode(valid, features, schema)
        encoded_train = train_x.copy()
        encoded_train[TARGET] = train[TARGET].to_numpy()
        models = fit_models(encoded_train, features, params, args.threads)
        prediction = model_predictions(models, valid_x)
        part_columns = [column for column in
                        ['asin', '自定义sku', '站点', '当前年月',
                         '目标月', '预测距离', TARGET] if column in valid]
        part = valid[part_columns].copy()
        part['origin'] = origin
        part['target'] = valid[TARGET].to_numpy()
        for name, values in prediction.items():
            part[name] = values
        rows.append(part)
        fold_reports[origin] = {
            'train_rows': len(train), 'validation_rows': len(valid),
            'base': business_metrics(valid[TARGET], prediction['base_prediction']),
            'expert': business_metrics(valid[TARGET], prediction['expert_prediction']),
            'gate': gate_metrics(valid[TARGET], prediction['gate_probability']),
        }
        log(f'{origin}: base WAPE={fold_reports[origin]["base"]["overall"]["wape"]:.4f}; '
            f'expert={fold_reports[origin]["expert"]["overall"]["wape"]:.4f}; '
            f'gate AUC={fold_reports[origin]["gate"]["auc"]:.4f}')

    predictions = pd.concat(rows, ignore_index=True)
    cv = predictions[predictions['origin'].isin(CV_ORIGINS)].reset_index(drop=True)
    holdout = predictions[predictions['origin'].eq(HOLDOUT)].reset_index(drop=True)
    selected = select_blend(cv)
    blend = {'strength': selected['strength'], 'power': selected['power']}
    log(f'Selected strength={blend["strength"]}, power={blend["power"]}; '
        f'improved folds={selected["improved_folds"]}')

    predictions['selected_prediction'] = blend_predictions(
        predictions['base_prediction'], predictions['expert_prediction'],
        predictions['gate_probability'], blend['strength'], blend['power'])
    cv_selected = predictions[predictions['origin'].isin(CV_ORIGINS)]
    holdout_selected = predictions[predictions['origin'].eq(HOLDOUT)]
    cv_metrics = business_metrics(cv_selected['target'], cv_selected['selected_prediction'])
    holdout_base = business_metrics(holdout['target'], holdout['base_prediction'])
    holdout_metrics = business_metrics(
        holdout_selected['target'], holdout_selected['selected_prediction'])
    by_horizon = []
    for horizon, group in holdout_selected.groupby('预测距离', observed=True):
        by_horizon.append(dict(
            horizon=int(horizon),
            base=metrics(group['target'], group['base_prediction']),
            selected=metrics(group['target'], group['selected_prediction'])))

    output.mkdir(parents=True)
    predictions.to_csv(output / 'rolling_predictions.csv', index=False,
                       encoding='utf-8-sig')
    holdout_selected.to_csv(output / 'holdout_predictions.csv', index=False,
                            encoding='utf-8-sig')
    report = {
        'cv_origins': list(CV_ORIGINS), 'comparison_origin': HOLDOUT,
        'comparison_status': 'reused comparison; not a fresh blind holdout',
        'features': features, 'parameters': params, 'blend': blend,
        'selection': selected, 'folds': fold_reports,
        'cv_selected': cv_metrics, 'holdout_base': holdout_base,
        'holdout_selected': holdout_metrics, 'holdout_by_horizon': by_horizon,
    }
    dump(output / 'evaluation.json', report)

    full_x, full_schema = encode(data, features)
    encoded_full = full_x.copy()
    encoded_full[TARGET] = data[TARGET].to_numpy()
    final_models = fit_models(encoded_full, features, params, args.threads)
    final_models['base'].booster_.save_model(str(output / 'base_model.txt'))
    final_models['expert'].booster_.save_model(str(output / 'expert_model.txt'))
    final_models['gate'].booster_.save_model(str(output / 'gate_model.txt'))
    versions = {name: importlib.metadata.version(name) for name in
                ['lightgbm', 'pandas', 'numpy', 'scikit-learn', 'scipy']}
    metadata = {
        'model_type': 'high_velocity_expert', 'features': features,
        'categories': full_schema, 'supported_horizons': [1, 2, 3],
        'blend': blend, 'high_sales_threshold': 20,
        'expert_training_weights': {'0_20': 1, '21_100': 2, '101_plus': 3},
        'parameters': params, 'rows': len(data), 'seed': SEED,
        'input_sha256': source_hash, 'versions': versions,
        'python': platform.python_version(),
        'trained_through_target': str(pd.Period(
            ordinal=int(data['_target'].max()), freq='M')),
        'prediction_postprocessing': 'soft gate blend; clip lower bound to zero',
    }
    dump(output / 'metadata.json', metadata)

    sample = data.sample(n=min(1000, len(data)), random_state=SEED)
    sample_x, _ = encode(sample, features, full_schema)
    components = model_predictions(final_models, sample_x)
    before = blend_predictions(
        components['base_prediction'], components['expert_prediction'],
        components['gate_probability'], blend['strength'], blend['power'])
    after = predict_high_velocity_expert(sample, output)
    np.testing.assert_allclose(before, after, rtol=1e-10, atol=1e-10)
    if hashlib.sha256(source.read_bytes()).hexdigest() != source_hash:
        raise ValueError('Input changed during training')

    elapsed = time.monotonic() - started
    released = blend['strength'] > 0
    lines = [
        '# 高动销专家模型滚动验证', '',
        f'数据：{source}；{len(data):,} 行；{len(features)} 个预测时可用特征。',
        f'选择折：{"、".join(CV_ORIGINS)}；2026-05 为复用对照，不是全新盲测。', '',
        f'选择混合强度 {blend["strength"]:.2f}、概率幂次 {blend["power"]:.2f}；'
        f'高销量 WAPE 改善折数 {selected["improved_folds"]}/{len(CV_ORIGINS)}。',
        f'发布非零专家：{"是" if released else "否，安全约束选择基础模型"}。', '',
        '|范围|基础/对照 WAPE|专家混合 WAPE|基础/对照 Bias|专家混合 Bias|',
        '|---|---:|---:|---:|---:|',
        f'|四折总体|{percent(selected["baseline_metrics"]["overall"]["wape"])}|'
        f'{percent(cv_metrics["overall"]["wape"])}|'
        f'{percent(selected["baseline_metrics"]["overall"]["bias"])}|'
        f'{percent(cv_metrics["overall"]["bias"])}|',
        f'|四折 21+|{percent(selected["baseline_metrics"]["sales_21_plus"]["wape"])}|'
        f'{percent(cv_metrics["sales_21_plus"]["wape"])}|'
        f'{percent(selected["baseline_metrics"]["sales_21_plus"]["bias"])}|'
        f'{percent(cv_metrics["sales_21_plus"]["bias"])}|',
        f'|2026-05 总体|{percent(holdout_base["overall"]["wape"])}|'
        f'{percent(holdout_metrics["overall"]["wape"])}|'
        f'{percent(holdout_base["overall"]["bias"])}|'
        f'{percent(holdout_metrics["overall"]["bias"])}|',
        f'|2026-05 21+|{percent(holdout_base["sales_21_plus"]["wape"])}|'
        f'{percent(holdout_metrics["sales_21_plus"]["wape"])}|'
        f'{percent(holdout_base["sales_21_plus"]["bias"])}|'
        f'{percent(holdout_metrics["sales_21_plus"]["bias"])}|', '',
        '门控只使用预测时可知特征；目标销量仅用于训练标签、专家权重和离线评估。',
        f'训练耗时：{elapsed / 60:.1f} 分钟。',
    ]
    (output / 'report.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    dump(output / 'verification.json', {
        'reload_rows': len(sample), 'reload_equal': True,
        'input_unchanged': True, 'selected_nonzero_expert': released,
        'elapsed_seconds': elapsed,
        'completed_at': time.strftime('%Y-%m-%d %H:%M:%S'),
    })
    (output / 'requirements-lock.txt').write_text(
        '\n'.join(f'{name}=={version}' for name, version in versions.items()) + '\n',
        encoding='utf-8')
    log(f'COMPLETE {output.resolve()} in {elapsed:.1f}s')


if __name__ == '__main__':
    main()
