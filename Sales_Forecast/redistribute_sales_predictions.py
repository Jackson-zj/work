"""Reallocate forecast volume within origin, horizon and site using known history."""

import argparse
import itertools
import json
from pathlib import Path

import numpy as np
import pandas as pd

from calibrate_sales_predictions import CV_ORIGINS, HOLDOUT, KEY, attach_history, describe, score_candidate
from sales_model import TARGET


def redistribute(frame, donor_threshold, receiver_threshold, history_threshold, fraction):
    if not 0 <= fraction <= 1 or donor_threshold >= receiver_threshold:
        raise ValueError('Invalid redistribution parameters')
    data = frame.reset_index(drop=True)
    prediction = pd.to_numeric(data['prediction'], errors='raise').to_numpy(dtype=float)
    recent = pd.to_numeric(data['近三月平均销量'], errors='coerce').to_numpy(dtype=float)
    streak = pd.to_numeric(data['连续零销量月数'], errors='coerce').to_numpy(dtype=float)
    if not np.isfinite(prediction).all() or (prediction < 0).any():
        raise ValueError('Predictions must be finite and nonnegative')
    result = prediction.copy()
    for indices in data.groupby(['origin', '站点', '预测距离']).indices.values():
        donor = indices[(prediction[indices] <= donor_threshold) &
                        ((recent[indices] <= donor_threshold) | (streak[indices] >= 1))]
        receiver = indices[(prediction[indices] >= receiver_threshold) &
                           (recent[indices] >= history_threshold)]
        if len(donor) == 0 or len(receiver) == 0:
            continue
        removed = result[donor] * fraction
        result[donor] -= removed
        shares = prediction[receiver] / prediction[receiver].sum()
        result[receiver] += removed.sum() * shares
    return result


def baseline_limits(actual, prediction):
    y = np.asarray(actual, dtype=float)
    p = np.asarray(prediction, dtype=float)
    low = y <= 20
    mid = (y > 20) & (y <= 100)
    top = y > 100
    return {'total_wape': float(np.abs(y - p).sum() / y.sum()),
            'low_error': float(np.abs(y[low] - p[low]).sum()),
            'high_wape': float(np.abs(y[~low] - p[~low]).sum() / y[~low].sum()),
            'mid_wape': float(np.abs(y[mid] - p[mid]).sum() / y[mid].sum()),
            'top_wape': float(np.abs(y[top] - p[top]).sum() / y[top].sum())}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--predictions', default='outputs/high_sales_weighting_history_20260923_v2/all_predictions.csv')
    parser.add_argument('--history', default='outputs/feature_training_1_3_20260922/training.csv')
    parser.add_argument('--output', default='outputs/sales_redistribution_20260923')
    args = parser.parse_args()
    out = Path(args.output)
    if out.exists() and any(out.iterdir()):
        raise ValueError('Output directory is not empty')
    dtype = {'asin': str, '自定义sku': str}
    predictions = pd.read_csv(args.predictions, dtype=dtype)
    predictions = predictions.loc[predictions['scheme'] == 'unweighted'].copy()
    history = pd.read_csv(args.history, dtype=dtype,
                          usecols=KEY + ['近三月平均销量', '连续零销量月数'])
    data = attach_history(predictions, history)
    cv = data.loc[data['origin'].isin(CV_ORIGINS)].copy()
    holdout = data.loc[data['origin'] == HOLDOUT].copy()
    baseline = baseline_limits(cv[TARGET], cv['prediction'])
    choices = []
    for donor_threshold, receiver_threshold, history_threshold, fraction in itertools.product(
            (10.0, 20.0, 40.0), (50.0, 80.0, 120.0), (10.0, 20.0, 40.0),
            (0.0, .1, .2, .3, .4)):
        if donor_threshold >= receiver_threshold:
            continue
        config = dict(donor_threshold=donor_threshold, receiver_threshold=receiver_threshold,
                      history_threshold=history_threshold, fraction=fraction)
        calibrated = redistribute(cv, **config)
        score = score_candidate(cv[TARGET], calibrated, baseline)
        if score is not None:
            choices.append((score, config))
    if not choices:
        raise ValueError('No redistribution meets CV guardrails')
    score, config = min(choices, key=lambda item: item[0])
    cv['calibrated'] = redistribute(cv, **config)
    holdout['calibrated'] = redistribute(holdout, **config)
    report = {
        'selection_origins': CV_ORIGINS, 'comparison_origin': HOLDOUT,
        'selection_score': score, 'config': config, 'eligible_candidates': len(choices),
        'cv_baseline': describe(cv[TARGET], cv['prediction']),
        'cv_calibrated': describe(cv[TARGET], cv['calibrated']),
        'comparison_baseline': describe(holdout[TARGET], holdout['prediction']),
        'comparison_calibrated': describe(holdout[TARGET], holdout['calibrated']),
    }
    out.mkdir(parents=True)
    holdout.to_csv(out/'comparison_predictions.csv', index=False, encoding='utf-8-sig')
    (out/'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')
    (out/'calibration.json').write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'config': config, 'cv_calibrated': report['cv_calibrated'],
                      'comparison_calibrated': report['comparison_calibrated']},
                     ensure_ascii=False, indent=2), flush=True)


if __name__ == '__main__':
    main()
