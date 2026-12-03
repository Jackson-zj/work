"""Train a guarded LightGBM high-velocity plus XGBoost ensemble."""

import argparse
import hashlib
import importlib.metadata
import json
import platform
import time
from pathlib import Path

import numpy as np
import pandas as pd
import xgboost as xgb

from high_velocity_expert import blend_predictions as blend_expert
from high_velocity_expert import business_metrics
from historical_features import EXTRA_FEATURES
from sales_model import TARGET, encode, metrics, prepare
from train_high_velocity_expert import (CV_ORIGINS, HOLDOUT, fit_models,
                                        model_predictions, official_params,
                                        strict_split)
from train_sales_model import SEED, dump, filter_training_horizons, log, percent
from tree_ensemble import (blend_predictions, lookup_weights,
                           predict_tree_ensemble, select_weight_table)
from xgboost_sales_model import encode_xgboost


def fit_xgboost_component(frame, features, params, threads):
    options = dict(params)
    options.update(random_state=SEED, n_jobs=threads, tree_method='hist',
                   eval_metric='mae')
    model = xgb.XGBRegressor(**options)
    model.fit(frame[features], frame[TARGET])
    return model


def build_metadata(features, lightgbm_categories, xgboost_categories,
                   weight_table, expert_blend, rows, source_hash,
                   lgb_params, xgb_params):
    return {
        'model_type': 'lightgbm_xgboost_ensemble',
        'features': list(features),
        'lightgbm_categories': lightgbm_categories,
        'xgboost_categories': xgboost_categories,
        'supported_horizons': [1, 2, 3],
        'weight_table': weight_table,
        'expert_blend': expert_blend,
        'rows': int(rows),
        'seed': SEED,
        'input_sha256': source_hash,
        'lightgbm_parameters': lgb_params,
        'xgboost_parameters': xgb_params,
        'prediction_postprocessing': 'guarded convex blend; clip lower bound to zero',
    }


def load_xgboost_params(path, smoke=False):
    saved = json.loads(Path(path).read_text(encoding='utf-8'))
    params = dict(saved['parameters'])
    params['n_estimators'] = int(saved['n_estimators'])
    if smoke:
        params['n_estimators'] = min(50, params['n_estimators'])
    return params


def component_metrics(frame, column):
    return business_metrics(frame['target'], frame[column])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', default='outputs/feature_training_1_3_20260922/training.csv')
    parser.add_argument('--lightgbm-metadata', default='outputs/lightgbm_sales_unified_1_3/metadata.json')
    parser.add_argument('--expert-metadata', default='outputs/high_velocity_expert_1_3_20260928/metadata.json')
    parser.add_argument('--xgboost-params', default='outputs/xgboost_sales_unified_1_3/best_params.json')
    parser.add_argument('--output', default='outputs/lightgbm_xgboost_ensemble_1_3_20260928')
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
    features = [name for name in all_features
                if name not in set(EXTRA_FEATURES.values())]
    lightgbm_params = official_params(args.lightgbm_metadata, args.threads, args.smoke)
    xgboost_params = load_xgboost_params(args.xgboost_params, args.smoke)
    expert_metadata = json.loads(Path(args.expert_metadata).read_text(encoding='utf-8'))
    expert_blend = dict(expert_metadata['blend'])
    log(f'Loaded {len(data):,} rows, {len(features)} shared features')

    rows = []
    fold_reports = {}
    for origin in (*CV_ORIGINS, HOLDOUT):
        train, valid = strict_split(data, origin)
        if (train.empty or valid.empty or
                train['_target'].max() >= pd.Period(origin, freq='M').ordinal):
            raise ValueError(f'Invalid temporal split: {origin}')
        lightgbm_train, lightgbm_schema = encode(train, features)
        lightgbm_valid, _ = encode(valid, features, lightgbm_schema)
        encoded_lightgbm = lightgbm_train.copy()
        encoded_lightgbm[TARGET] = train[TARGET].to_numpy()
        lightgbm_models = fit_models(
            encoded_lightgbm, features, lightgbm_params, args.threads)
        lightgbm_parts = model_predictions(lightgbm_models, lightgbm_valid)
        lightgbm_prediction = blend_expert(
            lightgbm_parts['base_prediction'], lightgbm_parts['expert_prediction'],
            lightgbm_parts['gate_probability'],
            expert_blend['strength'], expert_blend['power'])

        xgboost_train, xgboost_schema = encode_xgboost(train, features)
        xgboost_valid, _ = encode_xgboost(valid, features, xgboost_schema)
        encoded_xgboost = xgboost_train.copy()
        encoded_xgboost[TARGET] = train[TARGET].to_numpy()
        xgboost_model = fit_xgboost_component(
            encoded_xgboost, features, xgboost_params, args.threads)
        xgboost_prediction = np.maximum(0, xgboost_model.predict(xgboost_valid))

        columns = [name for name in ['asin', '自定义sku', '站点', '当前年月',
                   '目标月', '预测距离', TARGET] if name in valid]
        part = valid[columns].copy()
        part['origin'] = origin
        part['target'] = valid[TARGET].to_numpy()
        part['lightgbm_prediction'] = lightgbm_prediction
        part['xgboost_prediction'] = xgboost_prediction
        part['gate_probability'] = lightgbm_parts['gate_probability']
        rows.append(part)
        fold_reports[origin] = {
            'train_rows': len(train), 'validation_rows': len(valid),
            'lightgbm': component_metrics(part, 'lightgbm_prediction'),
            'xgboost': component_metrics(part, 'xgboost_prediction'),
        }
        log(f'{origin}: LightGBM={fold_reports[origin]["lightgbm"]["overall"]["wape"]:.4f}; '
            f'XGBoost={fold_reports[origin]["xgboost"]["overall"]["wape"]:.4f}')

    predictions = pd.concat(rows, ignore_index=True)
    cv_mask = predictions['origin'].isin(CV_ORIGINS)
    cv = predictions.loc[cv_mask].reset_index(drop=True)
    weight_table = select_weight_table(cv)
    predictions['xgboost_weight'] = lookup_weights(
        predictions, predictions['gate_probability'], weight_table)
    predictions['ensemble_prediction'] = blend_predictions(
        predictions['lightgbm_prediction'], predictions['xgboost_prediction'],
        predictions['xgboost_weight'])
    cv_result = predictions.loc[cv_mask]
    comparison = predictions.loc[predictions['origin'].eq(HOLDOUT)]
    evaluation = {
        'cv_origins': list(CV_ORIGINS),
        'comparison_origin': HOLDOUT,
        'comparison_status': 'reused comparison; not a fresh blind holdout',
        'weight_table': weight_table,
        'folds': fold_reports,
        'cv': {name: component_metrics(cv_result, column) for name, column in {
            'lightgbm': 'lightgbm_prediction', 'xgboost': 'xgboost_prediction',
            'ensemble': 'ensemble_prediction'}.items()},
        'comparison': {name: component_metrics(comparison, column) for name, column in {
            'lightgbm': 'lightgbm_prediction', 'xgboost': 'xgboost_prediction',
            'ensemble': 'ensemble_prediction'}.items()},
        'comparison_by_horizon': {
            str(int(horizon)): {name: metrics(group['target'], group[column])
                for name, column in {'lightgbm': 'lightgbm_prediction',
                                     'xgboost': 'xgboost_prediction',
                                     'ensemble': 'ensemble_prediction'}.items()}
            for horizon, group in comparison.groupby('预测距离', observed=True)},
        'cv_by_fold': {
            str(origin): {name: metrics(group['target'], group[column])
                for name, column in {'lightgbm': 'lightgbm_prediction',
                                     'xgboost': 'xgboost_prediction',
                                     'ensemble': 'ensemble_prediction'}.items()}
            for origin, group in cv_result.groupby('origin', observed=True)},
    }

    output.mkdir(parents=True)
    predictions.to_csv(output / 'rolling_predictions.csv', index=False,
                       encoding='utf-8-sig')
    comparison.to_csv(output / 'comparison_predictions.csv', index=False,
                      encoding='utf-8-sig')
    dump(output / 'evaluation.json', evaluation)

    lightgbm_full, lightgbm_schema = encode(data, features)
    encoded_lightgbm = lightgbm_full.copy()
    encoded_lightgbm[TARGET] = data[TARGET].to_numpy()
    final_lightgbm = fit_models(
        encoded_lightgbm, features, lightgbm_params, args.threads)
    final_lightgbm['base'].booster_.save_model(str(output / 'base_model.txt'))
    final_lightgbm['expert'].booster_.save_model(str(output / 'expert_model.txt'))
    final_lightgbm['gate'].booster_.save_model(str(output / 'gate_model.txt'))
    xgboost_full, xgboost_schema = encode_xgboost(data, features)
    encoded_xgboost = xgboost_full.copy()
    encoded_xgboost[TARGET] = data[TARGET].to_numpy()
    final_xgboost = fit_xgboost_component(
        encoded_xgboost, features, xgboost_params, args.threads)
    final_xgboost.save_model(output / 'xgboost_model.json')

    metadata = build_metadata(
        features, lightgbm_schema, xgboost_schema, weight_table,
        expert_blend, len(data), source_hash, lightgbm_params, xgboost_params)
    metadata['versions'] = {name: importlib.metadata.version(name) for name in
                            ['lightgbm', 'xgboost', 'pandas', 'numpy',
                             'scikit-learn', 'scipy']}
    metadata['python'] = platform.python_version()
    metadata['trained_through_target'] = str(pd.Period(
        ordinal=int(data['_target'].max()), freq='M'))
    dump(output / 'metadata.json', metadata)

    sample = data.sample(n=min(1000, len(data)), random_state=SEED)
    sample_lightgbm, _ = encode(sample, features, lightgbm_schema)
    sample_parts = model_predictions(final_lightgbm, sample_lightgbm)
    sample_lgb_prediction = blend_expert(
        sample_parts['base_prediction'], sample_parts['expert_prediction'],
        sample_parts['gate_probability'],
        expert_blend['strength'], expert_blend['power'])
    sample_xgboost, _ = encode_xgboost(sample, features, xgboost_schema)
    sample_xgb_prediction = np.maximum(0, final_xgboost.predict(sample_xgboost))
    sample_weights = lookup_weights(
        sample, sample_parts['gate_probability'], weight_table)
    before_reload = blend_predictions(
        sample_lgb_prediction, sample_xgb_prediction, sample_weights)
    reloaded = predict_tree_ensemble(sample, output, return_components=True)
    np.testing.assert_allclose(before_reload, reloaded['prediction'],
                               rtol=1e-6, atol=1e-6)
    if not np.isfinite(reloaded['prediction']).all() or (reloaded['prediction'] < 0).any():
        raise ValueError('Reloaded ensemble returned invalid predictions')
    if hashlib.sha256(source.read_bytes()).hexdigest() != source_hash:
        raise ValueError('Input changed during training')

    elapsed = time.monotonic() - started
    cv_metrics = evaluation['cv']
    cmp_metrics = evaluation['comparison']
    nonzero = any(value > 0 for value in
                  [weight_table['global'], *weight_table['horizons'].values(),
                   *weight_table['bands'].values()])
    lines = [
        '# LightGBM 与 XGBoost 融合模型滚动验证', '',
        f'数据：{source}；{len(data):,} 行；共享 {len(features)} 个预测时可用特征。',
        f'选择折：{"、".join(CV_ORIGINS)}；2026-05 为复用历史对照。', '',
        '|范围|LightGBM WAPE|XGBoost WAPE|融合 WAPE|LightGBM Bias|融合 Bias|',
        '|---|---:|---:|---:|---:|---:|',
        f'|四折总体|{percent(cv_metrics["lightgbm"]["overall"]["wape"])}|'
        f'{percent(cv_metrics["xgboost"]["overall"]["wape"])}|'
        f'{percent(cv_metrics["ensemble"]["overall"]["wape"])}|'
        f'{percent(cv_metrics["lightgbm"]["overall"]["bias"])}|'
        f'{percent(cv_metrics["ensemble"]["overall"]["bias"])}|',
        f'|四折 21+|{percent(cv_metrics["lightgbm"]["sales_21_plus"]["wape"])}|'
        f'{percent(cv_metrics["xgboost"]["sales_21_plus"]["wape"])}|'
        f'{percent(cv_metrics["ensemble"]["sales_21_plus"]["wape"])}|'
        f'{percent(cv_metrics["lightgbm"]["sales_21_plus"]["bias"])}|'
        f'{percent(cv_metrics["ensemble"]["sales_21_plus"]["bias"])}|',
        f'|2026-05 总体|{percent(cmp_metrics["lightgbm"]["overall"]["wape"])}|'
        f'{percent(cmp_metrics["xgboost"]["overall"]["wape"])}|'
        f'{percent(cmp_metrics["ensemble"]["overall"]["wape"])}|'
        f'{percent(cmp_metrics["lightgbm"]["overall"]["bias"])}|'
        f'{percent(cmp_metrics["ensemble"]["overall"]["bias"])}|', '',
        f'发布非零 XGBoost 权重：{"是" if nonzero else "否，回退 LightGBM"}。',
        f'权重表：`{json.dumps(weight_table, ensure_ascii=False)}`。',
        f'训练耗时：{elapsed / 60:.1f} 分钟。',
    ]
    (output / 'report.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    dump(output / 'verification.json', {
        'reload_rows': len(sample), 'reload_equal': True,
        'reload_finite_nonnegative': True,
        'input_unchanged': True, 'selected_nonzero_xgboost': nonzero,
        'elapsed_seconds': elapsed,
        'completed_at': time.strftime('%Y-%m-%d %H:%M:%S'),
    })
    (output / 'requirements-lock.txt').write_text(
        '\n'.join(f'{name}=={version}' for name, version in metadata['versions'].items()) + '\n',
        encoding='utf-8')
    log(f'COMPLETE {output.resolve()} in {elapsed:.1f}s')


if __name__ == '__main__':
    main()
