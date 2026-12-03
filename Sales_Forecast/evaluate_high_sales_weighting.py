"""Optimize Tweedie training for higher-volume sales while preserving temporal evaluation."""

import argparse
import json
from pathlib import Path

import lightgbm as lgb
import numpy as np
import pandas as pd

from historical_features import EXTRA_FEATURES
from sales_model import TARGET, encode, metrics, prepare

CV_ORIGINS = ('2025-06', '2025-08', '2025-11', '2026-02')
HOLDOUT = '2026-05'
SCHEMES = {
    'unweighted': (1.0, 1.0, 1.0),
    'high_2_3': (1.0, 2.0, 3.0),
    'high_2_4': (1.0, 2.0, 4.0),
    'high_3_5': (1.0, 3.0, 5.0),
}


def sales_weights(labels, weights):
    values = pd.to_numeric(labels, errors='raise').to_numpy()
    low, medium, high = weights
    return np.where(values <= 20, low, np.where(values <= 100, medium, high))


def apply_prediction_calibration(prediction, threshold, scale, actual=None):
    values = np.maximum(0, np.asarray(prediction, dtype=float)).copy()
    values[values > threshold] *= scale
    return values


def business_metrics(actual, prediction):
    actual = pd.Series(actual).reset_index(drop=True)
    prediction = np.asarray(prediction, dtype=float)
    result = {'overall': metrics(actual, prediction)}
    for name, mask in {
        'positive_only': actual > 0,
        'sales_21_100': actual.between(21, 100),
        'sales_101_plus': actual > 100,
        'sales_21_plus': actual > 20,
    }.items():
        result[name] = metrics(actual[mask], prediction[mask.to_numpy()]) if mask.any() else None
    return result


def strict_split(frame, origin):
    ordinal = pd.Period(origin, freq='M').ordinal
    return (frame.loc[frame['_target'] < ordinal].copy(),
            frame.loc[frame['_current'] == ordinal].copy())


def official_params(path, threads):
    saved = json.loads(Path(path).read_text(encoding='utf-8'))
    params = dict(saved['parameters'])
    if params.get('objective') != 'tweedie':
        raise ValueError('Official model metadata does not use Tweedie')
    return {**params, 'n_estimators': int(saved['n_estimators']),
            'random_state': 20260917, 'n_jobs': threads, 'verbosity': -1,
            'deterministic': True, 'force_col_wise': True,
            'subsample_freq': 1, 'metric': 'None'}


def fit_predict(train, valid, features, params, weights):
    x, schema = encode(train, features)
    vx, _ = encode(valid, features, schema)
    model = lgb.LGBMRegressor(**params)
    model.fit(x, train[TARGET], sample_weight=sales_weights(train[TARGET], weights))
    return np.maximum(0, model.predict(vx))


def calibration_choice(actual, prediction):
    best = None
    for threshold in (20.0, 40.0, 80.0):
        for scale in np.arange(1.0, 1.301, .025):
            adjusted = apply_prediction_calibration(prediction, threshold, float(scale))
            report = business_metrics(actual, adjusted)
            high = report['sales_21_plus']
            score = high['wape'] + .20 * abs(high['bias'])
            candidate = (score, threshold, float(scale), report)
            if best is None or candidate[0] < best[0]:
                best = candidate
    return {'score': best[0], 'threshold': best[1], 'scale': best[2], 'metrics': best[3]}


def select_candidate(options, max_total_wape_degradation=.01):
    baseline = options['unweighted_raw']['metrics']['overall']['wape']
    eligible = [(option['score'], name) for name, option in options.items()
                if option['metrics']['overall']['wape'] <= baseline + max_total_wape_degradation]
    if not eligible:
        raise ValueError('No candidate satisfies the total WAPE guardrail')
    return min(eligible)[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', default='outputs/feature_training_1_3_20260922/training.csv')
    parser.add_argument('--metadata', default='outputs/lightgbm_sales_unified_1_3/metadata.json')
    parser.add_argument('--output', default='outputs/high_sales_weighting_20260923')
    parser.add_argument('--feature-set', choices=('history', 'all'), default='history')
    parser.add_argument('--threads', type=int, default=8)
    args = parser.parse_args()
    output = Path(args.output)
    if output.exists() and any(output.iterdir()):
        raise ValueError('Output directory is not empty; choose a new versioned path')
    raw = pd.read_csv(args.input, dtype={'asin': str, '自定义sku': str})
    data, all_features = prepare(raw)
    features = ([f for f in all_features if f not in set(EXTRA_FEATURES.values())]
                if args.feature_set == 'history' else all_features)
    params = official_params(args.metadata, args.threads)
    rows = []
    fold_reports = {}
    for origin in (*CV_ORIGINS, HOLDOUT):
        train, valid = strict_split(data, origin)
        if train.empty or valid.empty or train['_target'].max() >= pd.Period(origin, freq='M').ordinal:
            raise ValueError(f'Invalid temporal split: {origin}')
        for name, scheme in SCHEMES.items():
            prediction = fit_predict(train, valid, features, params, scheme)
            part = valid[['asin', '自定义sku', '站点', '当前年月', '预测距离', TARGET]].copy()
            part['origin'] = origin
            part['scheme'] = name
            part['prediction'] = prediction
            rows.append(part)
            fold_reports.setdefault(origin, {})[name] = business_metrics(valid[TARGET], prediction)
            print(origin, name, fold_reports[origin][name]['sales_21_plus'], flush=True)
    predictions = pd.concat(rows, ignore_index=True)
    cv = predictions[predictions['origin'].isin(CV_ORIGINS)]
    holdout = predictions[predictions['origin'] == HOLDOUT]
    choices = {}
    for name in SCHEMES:
        part = cv[cv['scheme'] == name]
        raw_metrics = business_metrics(part[TARGET], part['prediction'])
        high = raw_metrics['sales_21_plus']
        choices[name + '_raw'] = {'score': high['wape'] + .20 * abs(high['bias']),
                                  'threshold': None, 'scale': 1.0, 'metrics': raw_metrics}
        choices[name + '_calibrated'] = calibration_choice(part[TARGET], part['prediction'])
    selected = select_candidate(choices)
    choice = choices[selected]
    selected_scheme = selected.removesuffix('_raw').removesuffix('_calibrated')
    selected_holdout = holdout[holdout['scheme'] == selected_scheme].copy()
    selected_holdout['calibrated_prediction'] = apply_prediction_calibration(
        selected_holdout['prediction'], choice['threshold'] or np.inf, choice['scale'])
    report = {
        'cv_origins': CV_ORIGINS, 'holdout': HOLDOUT, 'feature_set': args.feature_set,
        'schemes': SCHEMES, 'selection': {'selected': selected, 'scheme': selected_scheme, **choice},
        'cv_options': choices,
        'folds': fold_reports,
        'holdout_unweighted': business_metrics(
            holdout.loc[holdout['scheme'] == 'unweighted', TARGET],
            holdout.loc[holdout['scheme'] == 'unweighted', 'prediction']),
        'holdout_selected_raw': business_metrics(selected_holdout[TARGET], selected_holdout['prediction']),
        'holdout_selected_calibrated': business_metrics(
            selected_holdout[TARGET], selected_holdout['calibrated_prediction']),
        'params': params, 'features': features,
    }
    output.mkdir(parents=True)
    predictions.to_csv(output/'all_predictions.csv', index=False, encoding='utf-8-sig')
    selected_holdout.to_csv(output/'selected_holdout.csv', index=False, encoding='utf-8-sig')
    (output/'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')
    print(json.dumps(report['selection'], ensure_ascii=False, indent=2), flush=True)


if __name__ == '__main__':
    main()
