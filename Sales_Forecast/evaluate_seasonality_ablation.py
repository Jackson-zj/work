"""Matched rolling-origin ablation of seasonality features in the tree ensemble."""

import argparse
import hashlib
import json
import time
from pathlib import Path

import numpy as np
import pandas as pd

from high_velocity_expert import blend_predictions as blend_expert
from historical_features import EXTRA_FEATURES
from sales_model import TARGET, encode, metrics, prepare
from train_high_velocity_expert import (CV_ORIGINS, HOLDOUT, fit_models,
                                        model_predictions, strict_split)
from train_sales_model import SEED, dump, filter_training_horizons, log, percent
from train_tree_ensemble import fit_xgboost_component
from tree_ensemble import blend_predictions, lookup_weights, select_weight_table
from xgboost_sales_model import encode_xgboost

SEASONAL_FEATURES = ('目标月', '去年同月销量', '去年目标同月销量')


def feature_variants(features):
    features = list(features)
    return {
        'full': features,
        'without_target_month': [name for name in features if name != '目标月'],
        'without_yoy': [name for name in features
                        if name not in {'去年同月销量', '去年目标同月销量'}],
        'without_all_seasonality': [name for name in features
                                    if name not in set(SEASONAL_FEATURES)],
    }


def _segment(actual, prediction):
    result = metrics(pd.Series(actual).reset_index(drop=True), prediction)
    return {key: (float(value) if isinstance(value, (np.floating, float)) else int(value))
            for key, value in result.items()}


def matched_ablation_metrics(frame):
    required = {'row_id', 'variant', 'target', 'prediction', '预测距离', '目标月'}
    if not required.issubset(frame):
        raise ValueError(f'Missing ablation columns: {required - set(frame)}')
    variants = list(frame['variant'].drop_duplicates())
    if 'full' not in variants:
        raise ValueError('A full-model variant is required')
    reference_rows = set(frame.loc[frame['variant'].eq('full'), 'row_id'])
    if any(set(frame.loc[frame['variant'].eq(name), 'row_id']) != reference_rows
           for name in variants):
        raise ValueError('All ablation variants must contain identical rows')
    reports = {}
    full = frame.loc[frame['variant'].eq('full')]
    full_wape = _segment(full['target'], full['prediction'])['wape']
    for name in variants:
        part = frame.loc[frame['variant'].eq(name)]
        overall = _segment(part['target'], part['prediction'])
        overall['wape_change'] = overall['wape'] - full_wape
        high = part['target'].gt(20)
        report = {
            'overall': overall,
            'sales_21_plus': (_segment(part.loc[high, 'target'],
                                       part.loc[high, 'prediction'])
                              if high.any() else None),
            'by_horizon': {str(int(value)): _segment(group['target'], group['prediction'])
                           for value, group in part.groupby('预测距离', observed=True)},
            'by_target_month': {str(int(value)): _segment(group['target'], group['prediction'])
                                for value, group in part.groupby('目标月', observed=True)},
        }
        if 'origin' in part:
            full_by_fold = {str(origin): _segment(group['target'], group['prediction'])['wape']
                            for origin, group in full.groupby('origin', observed=True)}
            report['by_fold'] = {str(origin): _segment(group['target'], group['prediction'])
                                 for origin, group in part.groupby('origin', observed=True)}
            report['worse_fold_count'] = sum(
                value['wape'] > full_by_fold[origin]
                for origin, value in report['by_fold'].items())
        reports[name] = report
    return reports


def train_variant(data, features, lightgbm_params, xgboost_params,
                  expert_blend, threads):
    rows = []
    for origin in (*CV_ORIGINS, HOLDOUT):
        train, valid = strict_split(data, origin)
        if (train.empty or valid.empty or
                train['_target'].max() >= pd.Period(origin, freq='M').ordinal):
            raise ValueError(f'Invalid temporal split: {origin}')
        lgb_train, lgb_schema = encode(train, features)
        lgb_valid, _ = encode(valid, features, lgb_schema)
        lgb_frame = lgb_train.copy()
        lgb_frame[TARGET] = train[TARGET].to_numpy()
        lgb_models = fit_models(lgb_frame, features, lightgbm_params, threads)
        parts = model_predictions(lgb_models, lgb_valid)
        lgb_prediction = blend_expert(
            parts['base_prediction'], parts['expert_prediction'],
            parts['gate_probability'],
            expert_blend['strength'], expert_blend['power'])

        xgb_train, xgb_schema = encode_xgboost(train, features)
        xgb_valid, _ = encode_xgboost(valid, features, xgb_schema)
        xgb_frame = xgb_train.copy()
        xgb_frame[TARGET] = train[TARGET].to_numpy()
        xgb_model = fit_xgboost_component(
            xgb_frame, features, xgboost_params, threads)
        xgb_prediction = np.maximum(0, xgb_model.predict(xgb_valid))

        part = valid[['预测距离', '目标月', TARGET]].copy()
        part['row_id'] = valid.index.to_numpy()
        part['origin'] = origin
        part['target'] = valid[TARGET].to_numpy()
        part['lightgbm_prediction'] = lgb_prediction
        part['xgboost_prediction'] = xgb_prediction
        part['gate_probability'] = parts['gate_probability']
        rows.append(part)
        log(f'{origin}: {len(train):,} train; {len(valid):,} validation')
    predictions = pd.concat(rows, ignore_index=True)
    cv = predictions.loc[predictions['origin'].isin(CV_ORIGINS)].reset_index(drop=True)
    table = select_weight_table(cv)
    predictions['xgboost_weight'] = lookup_weights(
        predictions, predictions['gate_probability'], table)
    predictions['prediction'] = blend_predictions(
        predictions['lightgbm_prediction'], predictions['xgboost_prediction'],
        predictions['xgboost_weight'])
    return predictions, table


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', default='outputs/feature_training_1_3_20260922/training.csv')
    parser.add_argument('--ensemble-metadata', default='outputs/lightgbm_xgboost_ensemble_1_3_20260928_v2/metadata.json')
    parser.add_argument('--output', default='outputs/seasonality_ablation_1_3_20260929')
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
    base_features = [name for name in all_features
                     if name not in set(EXTRA_FEATURES.values())]
    metadata = json.loads(Path(args.ensemble_metadata).read_text(encoding='utf-8'))
    lightgbm_params = dict(metadata['lightgbm_parameters'])
    xgboost_params = dict(metadata['xgboost_parameters'])
    if args.smoke:
        lightgbm_params['n_estimators'] = min(50, lightgbm_params['n_estimators'])
        xgboost_params['n_estimators'] = min(50, xgboost_params['n_estimators'])
    variants = feature_variants(base_features)
    all_predictions = []
    weight_tables = {}
    for name, features in variants.items():
        log(f'VARIANT {name}: {len(features)} features')
        predictions, table = train_variant(
            data, features, lightgbm_params, xgboost_params,
            metadata['expert_blend'], args.threads)
        predictions['variant'] = name
        all_predictions.append(predictions)
        weight_tables[name] = table
    predictions = pd.concat(all_predictions, ignore_index=True)
    cv = predictions.loc[predictions['origin'].isin(CV_ORIGINS)].copy()
    comparison = predictions.loc[predictions['origin'].eq(HOLDOUT)].copy()
    cv_report = matched_ablation_metrics(cv)
    comparison_report = matched_ablation_metrics(comparison)
    effective = {
        name: (report['overall']['wape_change'] > 0 and
               report.get('worse_fold_count', 0) >= 3)
        for name, report in cv_report.items() if name != 'full'}
    report = {
        'cv_origins': list(CV_ORIGINS),
        'comparison_origin': HOLDOUT,
        'comparison_status': 'reused comparison; not a fresh blind holdout',
        'seasonal_features': list(SEASONAL_FEATURES),
        'variant_features': variants,
        'weight_tables': weight_tables,
        'cv': cv_report,
        'comparison': comparison_report,
        'effective_by_rule': effective,
        'rule': 'effective when pooled WAPE worsens and at least 3/4 folds worsen after removal',
    }
    output.mkdir(parents=True)
    predictions.to_csv(output / 'matched_predictions.csv', index=False,
                       encoding='utf-8-sig')
    dump(output / 'evaluation.json', report)
    lines = [
        '# 季节性特征消融实验', '',
        f'数据：{source}；{len(data):,} 行。选择折：{"、".join(CV_ORIGINS)}；'
        '2026-05 为复用历史对照。', '',
        '|方案|四折 WAPE|相对完整模型变化|变差折数|2026-05 WAPE|21+ WAPE|',
        '|---|---:|---:|---:|---:|---:|',
    ]
    labels = {'full': '完整模型', 'without_target_month': '删除目标月',
              'without_yoy': '删除两个去年同期',
              'without_all_seasonality': '删除全部季节特征'}
    for name in variants:
        cv_item = cv_report[name]
        cmp_item = comparison_report[name]
        lines.append(
            f'|{labels[name]}|{percent(cv_item["overall"]["wape"])}|'
            f'{cv_item["overall"]["wape_change"]:+.2%}|'
            f'{cv_item.get("worse_fold_count", 0)}/4|'
            f'{percent(cmp_item["overall"]["wape"])}|'
            f'{percent(cv_item["sales_21_plus"]["wape"])}|')
    lines += ['', '判定规则：删除特征后四折合并 WAPE 上升，并且至少 3/4 个折变差，'
              '才认为季节性信号具有稳定增益。', '',
              f'结论：`{json.dumps(effective, ensure_ascii=False)}`。',
              f'训练耗时：{(time.monotonic() - started) / 60:.1f} 分钟。']
    (output / 'report.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    dump(output / 'verification.json', {
        'matched_rows_per_variant': int(len(predictions) / len(variants)),
        'input_unchanged': hashlib.sha256(source.read_bytes()).hexdigest() == source_hash,
        'all_predictions_finite': bool(np.isfinite(predictions['prediction']).all()),
        'elapsed_seconds': time.monotonic() - started,
    })
    log(f'COMPLETE {output.resolve()}')


if __name__ == '__main__':
    main()
