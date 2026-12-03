"""Learn monotone prediction calibration from earlier rolling-origin forecasts."""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.isotonic import IsotonicRegression

from calibrate_sales_predictions import describe, score_candidate
from redistribute_sales_predictions import baseline_limits
from sales_model import TARGET

FIT_ORIGINS = ('2025-06', '2025-08', '2025-11')
VALIDATION_ORIGIN = '2026-02'
COMPARISON_ORIGIN = '2026-05'


def fit_calibrators(frame):
    result = {}
    for horizon, part in frame.groupby('预测距离'):
        model = IsotonicRegression(y_min=0, increasing=True, out_of_bounds='clip')
        model.fit(part['prediction'], part[TARGET])
        result[int(horizon)] = model
    return result


def apply_calibrators(frame, calibrators, shrink):
    if not 0 <= shrink <= 1:
        raise ValueError('Shrink must be in [0, 1]')
    prediction = pd.to_numeric(frame['prediction'], errors='raise').to_numpy(dtype=float)
    result = prediction.copy()
    for horizon, positions in frame.groupby('预测距离').indices.items():
        model = calibrators[int(horizon)]
        calibrated = model.predict(prediction[positions])
        result[positions] = (1 - shrink) * prediction[positions] + shrink * calibrated
    return np.maximum(0, result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--predictions', default='outputs/high_sales_weighting_history_20260923_v2/all_predictions.csv')
    parser.add_argument('--output', default='outputs/monotone_sales_calibration_20260923')
    args = parser.parse_args()
    out = Path(args.output)
    if out.exists() and any(out.iterdir()):
        raise ValueError('Output directory is not empty')
    data = pd.read_csv(args.predictions, dtype={'asin': str, '自定义sku': str})
    data = data.loc[data['scheme'].isin(('unweighted', 'high_2_3'))].copy()
    baseline_validation = data.loc[(data['scheme'] == 'unweighted') &
                                   (data['origin'] == VALIDATION_ORIGIN)]
    baseline_limit = baseline_limits(baseline_validation[TARGET], baseline_validation['prediction'])
    low_baseline = float(baseline_validation.loc[baseline_validation[TARGET] <= 20, 'prediction'].sum())
    choices = []
    for scheme in ('unweighted', 'high_2_3'):
        same = data.loc[data['scheme'] == scheme]
        fit = same.loc[same['origin'].isin(FIT_ORIGINS)]
        valid = same.loc[same['origin'] == VALIDATION_ORIGIN]
        calibrators = fit_calibrators(fit)
        for shrink in (0.0, .25, .5, .75, 1.0):
            prediction = apply_calibrators(valid, calibrators, shrink)
            low_prediction = float(prediction[valid[TARGET].to_numpy() <= 20].sum())
            if low_prediction > low_baseline:
                continue
            score = score_candidate(valid[TARGET], prediction, baseline_limit)
            if score is not None:
                choices.append((score, scheme, shrink))
    if not choices:
        raise ValueError('No monotone calibration meets validation guardrails')
    score, scheme, shrink = min(choices)
    selected = data.loc[data['scheme'] == scheme]
    final_fit = selected.loc[selected['origin'].isin((*FIT_ORIGINS, VALIDATION_ORIGIN))]
    calibrators = fit_calibrators(final_fit)
    comparison = selected.loc[selected['origin'] == COMPARISON_ORIGIN].copy()
    comparison['calibrated'] = apply_calibrators(comparison, calibrators, shrink)
    baseline = data.loc[(data['scheme'] == 'unweighted') &
                        (data['origin'] == COMPARISON_ORIGIN)]
    report = {'fit_origins': FIT_ORIGINS, 'validation_origin': VALIDATION_ORIGIN,
              'comparison_origin': COMPARISON_ORIGIN, 'selected_scheme': scheme,
              'shrink': shrink, 'validation_score': score, 'eligible_candidates': len(choices),
              'comparison_baseline': describe(baseline[TARGET], baseline['prediction']),
              'comparison_selected_raw': describe(comparison[TARGET], comparison['prediction']),
              'comparison_calibrated': describe(comparison[TARGET], comparison['calibrated'])}
    out.mkdir(parents=True)
    comparison.to_csv(out/'comparison_predictions.csv', index=False, encoding='utf-8-sig')
    (out/'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    artifact = {'scheme': scheme, 'shrink': shrink,
                'curves': {str(h): {'prediction': model.X_thresholds_.tolist(),
                                    'expected_sales': model.y_thresholds_.tolist()}
                           for h, model in calibrators.items()}}
    (out/'calibration.json').write_text(json.dumps(artifact, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False, indent=2), flush=True)


if __name__ == '__main__':
    main()
