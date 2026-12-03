"""Matched rolling-origin experiment for 1-3 month forecast features."""

import argparse
import json
from pathlib import Path

import lightgbm as lgb
import numpy as np
import pandas as pd

from historical_features import EXTRA_FEATURES, FEATURES, augment_asof
from sales_model import TARGET, encode, metrics, prepare

CV_ORIGINS = ('2025-06', '2025-08', '2025-11', '2026-02')
HOLDOUT = '2026-05'
PARAMS = dict(objective='regression', learning_rate=.05, num_leaves=31,
              min_child_samples=200, colsample_bytree=.9, reg_lambda=1,
              n_estimators=400, random_state=20260917, n_jobs=8,
              verbosity=-1, deterministic=True, force_col_wise=True)


def official_tweedie_params(metadata):
    parameters = dict(metadata['parameters'])
    if parameters.get('objective') != 'tweedie':
        raise ValueError('Saved model does not use Tweedie objective')
    return {**parameters, 'n_estimators': int(metadata['n_estimators']),
            'random_state': 20260917, 'n_jobs': 8, 'verbosity': -1,
            'deterministic': True, 'force_col_wise': True,
            'subsample_freq': 1, 'metric': 'None'}


def strict_split(frame, origin):
    ordinal = pd.Period(origin, freq='M').ordinal
    current = pd.PeriodIndex(frame['当前年月'], freq='M').asi8
    target = current + pd.to_numeric(frame['预测距离'], errors='raise').astype(int)
    return frame.loc[target < ordinal].copy(), frame.loc[current == ordinal].copy()


def matched_segment_metrics(frame):
    if frame[['baseline', 'candidate', TARGET]].isna().any().any():
        raise ValueError('Models must have predictions on identical labeled rows')
    def both(part):
        return {name: metrics(part[TARGET], part[name]) for name in ('baseline', 'candidate')}
    result = {'overall': both(frame)}
    for horizon, part in frame.groupby('预测距离'):
        result[f'horizon_{int(horizon)}'] = both(part)
    return result


def train_predict(train, valid, features, objective='regression', params=None):
    x, schema = encode(train, features)
    vx, _ = encode(valid, features, schema)
    model = lgb.LGBMRegressor(**(params if params is not None else {**PARAMS, 'objective': objective}))
    model.fit(x, train[TARGET])
    return np.maximum(0, model.predict(vx)), model, schema


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', default='data/training_cleaned.csv')
    parser.add_argument('--monthly', default='outputs/sales_training_202401_202608/monthly_merged.csv')
    parser.add_argument('--extra', help='Audited monthly operating fields CSV')
    parser.add_argument('--output', default='outputs/feature_optimization_1_3_20260922')
    parser.add_argument('--smoke', action='store_true')
    parser.add_argument('--candidate-objective', choices=('regression', 'regression_l1'), default='regression')
    parser.add_argument('--official-tweedie-metadata', help='Use saved official Tweedie params on both models')
    args = parser.parse_args()
    if args.official_tweedie_metadata and args.candidate_objective != 'regression':
        parser.error('--official-tweedie-metadata cannot be combined with --candidate-objective')
    tweedie_params = (official_tweedie_params(json.loads(Path(args.official_tweedie_metadata).read_text(encoding='utf-8')))
                      if args.official_tweedie_metadata else None)
    output = Path(args.output)
    if output.exists() and any(output.iterdir()):
        raise ValueError('Output directory is not empty; choose a new versioned path')
    raw = pd.read_csv(args.input, dtype={'asin': str, '自定义sku': str})
    raw = raw.loc[raw['预测距离'].isin((1, 2, 3))].copy()
    if args.smoke:
        keys = raw[['asin', '自定义sku', '站点']].drop_duplicates().sample(frac=.03, random_state=20260917)
        raw = raw.merge(keys, on=['asin', '自定义sku', '站点'], validate='many_to_one')
    monthly = pd.read_csv(args.monthly, dtype={'asin': str, '自定义sku': str})
    if args.extra:
        extra = pd.read_csv(args.extra, dtype={'asin': str, '自定义sku': str})
        monthly = monthly.merge(extra, on=['asin', '自定义sku', '站点', '年月'],
                                how='left', validate='one_to_one')
    enriched = augment_asof(raw, monthly)
    data, all_features = prepare(enriched)
    new_names = set(FEATURES) | set(EXTRA_FEATURES.values())
    baseline_features = [name for name in all_features if name not in new_names]
    candidate_features = baseline_features + [name for name in all_features if name in new_names and data[name].notna().any()]
    output.mkdir(parents=True)
    reports = {}
    predictions = []
    for origin in (*CV_ORIGINS, HOLDOUT):
        train, valid = strict_split(data, origin)
        if train.empty or valid.empty or train['_target'].max() >= pd.Period(origin, freq='M').ordinal:
            raise ValueError(f'Invalid temporal fold: {origin}')
        baseline, _, _ = train_predict(train, valid, baseline_features, params=tweedie_params)
        candidate, _, _ = train_predict(train, valid, candidate_features,
                                        args.candidate_objective, params=tweedie_params)
        compared = valid[['asin', '自定义sku', '站点', '当前年月', '预测距离', '近一月销量', TARGET]].copy()
        compared['baseline'] = baseline
        compared['candidate'] = candidate
        compared['origin'] = origin
        reports[origin] = matched_segment_metrics(compared)
        predictions.append(compared)
        print(origin, len(train), len(valid), reports[origin]['overall'], flush=True)
    all_preds = pd.concat(predictions, ignore_index=True)
    cv = all_preds.loc[all_preds['origin'].isin(CV_ORIGINS)]
    hold = all_preds.loc[all_preds['origin'] == HOLDOUT]
    reports['cv_pooled'] = matched_segment_metrics(cv)
    reports['holdout'] = matched_segment_metrics(hold)
    reports['holdout_by_site'] = {str(k): matched_segment_metrics(v)['overall'] for k, v in hold.groupby('站点')}
    bands = pd.cut(pd.to_numeric(hold['近一月销量'], errors='coerce'),
                   [-np.inf, 0, 5, 20, 100, np.inf], labels=['0', '1-5', '6-20', '21-100', '101+'])
    reports['holdout_by_history'] = {str(k): matched_segment_metrics(v)['overall'] for k, v in hold.groupby(bands, observed=True)}
    all_preds.to_csv(output/'matched_predictions.csv', index=False, encoding='utf-8-sig')
    (output/'report.json').write_text(json.dumps(reports, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')
    (output/'manifest.json').write_text(json.dumps({'cv_origins': CV_ORIGINS, 'holdout': HOLDOUT,
        'baseline_features': baseline_features, 'candidate_features': candidate_features,
        'params': PARAMS, 'smoke': args.smoke, 'extra': args.extra,
        'candidate_objective': args.candidate_objective,
        'official_tweedie_metadata': args.official_tweedie_metadata,
        'effective_params': tweedie_params or PARAMS}, ensure_ascii=False, indent=2), encoding='utf-8')


if __name__ == '__main__':
    main()
