"""Fit a prediction-time calibration for low and high sales from rolling forecasts."""

import argparse
import itertools
import json
from pathlib import Path

import numpy as np
import pandas as pd

from evaluate_high_sales_weighting import business_metrics
from sales_model import TARGET, metrics

KEY = ['asin', '自定义sku', '站点', '当前年月', '预测距离']
CV_ORIGINS = ('2025-06', '2025-08', '2025-11', '2026-02')
HOLDOUT = '2026-05'


def attach_history(predictions, history):
    columns = KEY + ['近三月平均销量', '连续零销量月数']
    if history.duplicated(KEY).any():
        raise ValueError('Duplicate history key')
    result = predictions.merge(history[columns], on=KEY, how='left', validate='many_to_one', indicator=True)
    if not result['_merge'].eq('both').all():
        raise ValueError('Missing history for prediction rows')
    return result.drop(columns='_merge')


def apply_shape_calibration(frame, low_scale, zero_scale, high_scale, high_threshold,
                            low_threshold=20):
    prediction = np.maximum(0, pd.to_numeric(frame['prediction'], errors='raise').to_numpy(dtype=float))
    recent = pd.to_numeric(frame['近三月平均销量'], errors='coerce').to_numpy(dtype=float)
    zero_streak = pd.to_numeric(frame['连续零销量月数'], errors='coerce').to_numpy(dtype=float)
    if not np.isfinite(prediction).all():
        raise ValueError('Predictions must be finite')
    low = (prediction <= low_threshold) & ((recent <= low_threshold) | (zero_streak >= 1))
    repeated_zero = low & (zero_streak >= 2)
    high = (prediction >= high_threshold) & (recent >= 20)
    adjusted = prediction.copy()
    adjusted[low] *= low_scale
    adjusted[repeated_zero] *= zero_scale
    adjusted[high] *= high_scale
    return adjusted


def route_weighted_prediction(frame, prediction_threshold, history_threshold):
    base = pd.to_numeric(frame['base_prediction'], errors='raise').to_numpy(dtype=float)
    weighted = pd.to_numeric(frame['weighted_prediction'], errors='raise').to_numpy(dtype=float)
    recent = pd.to_numeric(frame['近三月平均销量'], errors='coerce').to_numpy(dtype=float)
    if not np.isfinite(base).all() or not np.isfinite(weighted).all():
        raise ValueError('Model predictions must be finite')
    high_potential = (base >= prediction_threshold) & (recent >= history_threshold)
    return np.where(high_potential, weighted, base)


def score_candidate(actual, prediction, baseline):
    y = np.asarray(actual, dtype=float)
    p = np.asarray(prediction, dtype=float)
    total_wape = np.abs(y - p).sum() / y.sum()
    low_error = np.abs(y[y <= 20] - p[y <= 20]).sum()
    high = y > 20
    high_wape = np.abs(y[high] - p[high]).sum() / y[high].sum()
    high_bias = (p[high] - y[high]).sum() / y[high].sum()
    mid = (y > 20) & (y <= 100)
    top = y > 100
    mid_wape = np.abs(y[mid] - p[mid]).sum() / y[mid].sum()
    top_wape = np.abs(y[top] - p[top]).sum() / y[top].sum()
    if total_wape > baseline['total_wape'] + .01:
        return None
    if (high_wape > baseline['high_wape'] or mid_wape > baseline['mid_wape']
            or top_wape > baseline['top_wape']):
        return None
    return high_wape + .25 * abs(high_bias) + .20 * total_wape


def prefer_candidate(candidate, incumbent):
    return incumbent is None or candidate[0] < incumbent[0]


def describe(actual, prediction):
    result = business_metrics(actual, prediction)
    actual = np.asarray(actual, dtype=float)
    prediction = np.asarray(prediction, dtype=float)
    result['zero_actual_abs_error'] = float(prediction[actual == 0].sum())
    result['sales_1_20_abs_error'] = float(np.abs(actual[(actual > 0) & (actual <= 20)] -
                                                prediction[(actual > 0) & (actual <= 20)]).sum())
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--predictions', default='outputs/high_sales_weighting_history_20260923_v2/all_predictions.csv')
    parser.add_argument('--history', default='outputs/feature_training_1_3_20260922/training.csv')
    parser.add_argument('--output', default='outputs/sales_shape_calibration_20260923')
    args = parser.parse_args()
    out = Path(args.output)
    if out.exists() and any(out.iterdir()):
        raise ValueError('Output directory is not empty')
    dtype = {'asin': str, '自定义sku': str}
    predictions = pd.read_csv(args.predictions, dtype=dtype)
    history = pd.read_csv(args.history, dtype=dtype, usecols=KEY + ['近三月平均销量', '连续零销量月数'])
    data = attach_history(predictions, history)
    data = data.loc[data['scheme'].isin(('unweighted', 'high_2_3'))].copy()
    base_rows = data.loc[data['scheme'] == 'unweighted'].copy()
    weighted_rows = data.loc[data['scheme'] == 'high_2_3', KEY + ['origin', 'prediction']].rename(
        columns={'prediction': 'weighted_prediction'})
    wide = base_rows.rename(columns={'prediction': 'base_prediction'}).merge(
        weighted_rows, on=KEY + ['origin'], how='left', validate='one_to_one')
    if wide['weighted_prediction'].isna().any():
        raise ValueError('Weighted and unweighted predictions must match every row')
    hybrid_rows = []
    for prediction_threshold, history_threshold in itertools.product((20.0, 40.0, 60.0),
                                                                      (10.0, 20.0, 40.0)):
        hybrid = base_rows.copy()
        hybrid['prediction'] = route_weighted_prediction(wide, prediction_threshold,
                                                        history_threshold)
        hybrid['scheme'] = f'hybrid_{int(prediction_threshold)}_{int(history_threshold)}'
        hybrid_rows.append(hybrid)
    data = pd.concat([data, *hybrid_rows], ignore_index=True)
    cv = data.loc[data['origin'].isin(CV_ORIGINS)]
    holdout = data.loc[data['origin'] == HOLDOUT]
    base = cv.loc[cv['scheme'] == 'unweighted']
    base_y = base[TARGET].to_numpy(dtype=float)
    base_p = base['prediction'].to_numpy(dtype=float)
    baseline = {'total_wape': float(np.abs(base_y - base_p).sum() / base_y.sum()),
                'low_error': float(np.abs(base_y[base_y <= 20] - base_p[base_y <= 20]).sum()),
                'high_wape': float(np.abs(base_y[base_y > 20] - base_p[base_y > 20]).sum() /
                                   base_y[base_y > 20].sum()),
                'mid_wape': float(np.abs(base_y[(base_y > 20) & (base_y <= 100)] -
                                         base_p[(base_y > 20) & (base_y <= 100)]).sum() /
                                  base_y[(base_y > 20) & (base_y <= 100)].sum()),
                'top_wape': float(np.abs(base_y[base_y > 100] - base_p[base_y > 100]).sum() /
                                  base_y[base_y > 100].sum())}
    best = None
    for scheme in ('unweighted', 'high_2_3', *(row['scheme'].iloc[0] for row in hybrid_rows)):
        part = cv.loc[cv['scheme'] == scheme]
        for low_scale, zero_scale, high_scale, high_threshold, low_threshold in itertools.product(
                (1.0, .85, .7, .55), (1.0, .7, .5), (1.0, 1.05, 1.1, 1.15, 1.2, 1.3),
                (40.0, 60.0, 80.0), (5.0, 10.0, 20.0)):
            config = dict(low_scale=low_scale, zero_scale=zero_scale,
                          high_scale=high_scale, high_threshold=high_threshold,
                          low_threshold=low_threshold)
            adjusted = apply_shape_calibration(part, **config)
            score = score_candidate(part[TARGET], adjusted, baseline)
            if score is None:
                continue
            candidate = (score, scheme, config)
            if prefer_candidate(candidate, best):
                best = candidate
    if best is None:
        raise ValueError('No calibration meets the CV guardrails')
    _, scheme, config = best
    selected_cv = cv.loc[cv['scheme'] == scheme].copy()
    selected_holdout = holdout.loc[holdout['scheme'] == scheme].copy()
    selected_cv['calibrated'] = apply_shape_calibration(selected_cv, **config)
    selected_holdout['calibrated'] = apply_shape_calibration(selected_holdout, **config)
    baseline_holdout = holdout.loc[holdout['scheme'] == 'unweighted']
    raw_weighted_holdout = holdout.loc[holdout['scheme'] == 'high_2_3']
    report = {
        'selection_origins': CV_ORIGINS, 'comparison_origin': HOLDOUT,
        'selected_scheme': scheme, 'calibration': config, 'selection_score': best[0],
        'cv_baseline': describe(base[TARGET], base['prediction']),
        'cv_selected_raw': describe(selected_cv[TARGET], selected_cv['prediction']),
        'cv_selected_calibrated': describe(selected_cv[TARGET], selected_cv['calibrated']),
        'comparison_baseline': describe(baseline_holdout[TARGET], baseline_holdout['prediction']),
        'comparison_weighted_raw': describe(raw_weighted_holdout[TARGET], raw_weighted_holdout['prediction']),
        'comparison_selected_raw': describe(selected_holdout[TARGET], selected_holdout['prediction']),
        'comparison_selected_calibrated': describe(selected_holdout[TARGET], selected_holdout['calibrated']),
        'comparison_by_horizon': {str(h): describe(g[TARGET], g['calibrated'])
                                  for h, g in selected_holdout.groupby('预测距离')},
    }
    out.mkdir(parents=True)
    (out/'calibration.json').write_text(json.dumps({'scheme': scheme, **config}, ensure_ascii=False, indent=2), encoding='utf-8')
    (out/'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')
    selected_holdout.to_csv(out/'comparison_predictions.csv', index=False, encoding='utf-8-sig')
    print(json.dumps({'selected_scheme': scheme, 'calibration': config,
                      'cv': report['cv_selected_calibrated'],
                      'comparison': report['comparison_selected_calibrated']},
                     ensure_ascii=False, indent=2), flush=True)


if __name__ == '__main__':
    main()
