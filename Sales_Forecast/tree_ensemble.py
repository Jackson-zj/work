"""Guarded LightGBM high-velocity and XGBoost ensemble inference."""

import json
from pathlib import Path

import lightgbm as lgb
import numpy as np
import pandas as pd
import xgboost as xgb

from high_velocity_expert import blend_predictions as blend_expert
from sales_model import encode, metrics, validate_supported_horizons
from xgboost_sales_model import encode_xgboost


def blend_predictions(lightgbm_prediction, xgboost_prediction, weights):
    lightgbm_prediction = np.asarray(lightgbm_prediction, dtype=float)
    xgboost_prediction = np.asarray(xgboost_prediction, dtype=float)
    weights = np.asarray(weights, dtype=float)
    if not (lightgbm_prediction.shape == xgboost_prediction.shape == weights.shape):
        raise ValueError('Component predictions and weights must have the same shape')
    if (not np.isfinite(lightgbm_prediction).all() or
            not np.isfinite(xgboost_prediction).all() or
            not np.isfinite(weights).all() or
            ((weights < 0) | (weights > 1)).any()):
        raise ValueError('Predictions must be finite and weights must be in 0..1')
    return np.maximum(0, (1 - weights) * lightgbm_prediction +
                      weights * xgboost_prediction)


def probability_band(probability):
    values = np.clip(np.asarray(probability, dtype=float), 0, 1)
    return np.where(values < 1 / 3, 'low', np.where(values < 2 / 3, 'mid', 'high'))


def lookup_weights(frame, gate_probability, table):
    validate_supported_horizons(frame, [1, 2, 3])
    bands = probability_band(gate_probability)
    horizons = pd.to_numeric(frame['预测距离'], errors='raise').astype(int).to_numpy()
    result = []
    for horizon, band in zip(horizons, bands):
        key = f'{horizon}|{band}'
        result.append(table.get('bands', {}).get(
            key, table.get('horizons', {}).get(str(horizon), table['global'])))
    return np.asarray(result, dtype=float)


def _wape(actual, prediction):
    return metrics(pd.Series(actual).reset_index(drop=True), prediction)['wape']


def _best_weight(frame, candidates, max_fold_degradation, min_stable_folds):
    actual = frame['target'].to_numpy(float)
    lightgbm_prediction = frame['lightgbm_prediction'].to_numpy(float)
    xgboost_prediction = frame['xgboost_prediction'].to_numpy(float)
    component_wapes = (_wape(actual, lightgbm_prediction),
                       _wape(actual, xgboost_prediction))
    reference_wape = min(component_wapes)
    reference_prediction = (lightgbm_prediction if component_wapes[0] <= component_wapes[1]
                            else xgboost_prediction)
    reference_bias = abs(metrics(pd.Series(actual), reference_prediction)['bias'])
    high = actual > 20
    reference_high = (_wape(actual[high], reference_prediction[high])
                      if high.any() else None)
    eligible = []
    for weight in sorted(float(value) for value in candidates):
        prediction = blend_predictions(
            lightgbm_prediction, xgboost_prediction,
            np.full(len(frame), weight))
        pooled = _wape(actual, prediction)
        score = metrics(pd.Series(actual), prediction)
        stable = 0
        worst = 0.0
        for _, positions in frame.groupby('origin').indices.items():
            fold_actual = actual[positions]
            fold_candidate = prediction[positions]
            fold_lgb = lightgbm_prediction[positions]
            fold_xgb = xgboost_prediction[positions]
            fold_reference = min(_wape(fold_actual, fold_lgb),
                                 _wape(fold_actual, fold_xgb))
            degradation = _wape(fold_actual, fold_candidate) - fold_reference
            worst = max(worst, degradation)
            stable += degradation <= 1e-12
        high_ok = (reference_high is None or
                   _wape(actual[high], prediction[high]) <= reference_high + 1e-12)
        bias_ok = abs(score['bias']) <= reference_bias + .005
        if (pooled <= reference_wape + 1e-12 and
                stable >= min_stable_folds and
                worst <= max_fold_degradation and high_ok and bias_ok):
            eligible.append((pooled, weight))
    return min(eligible, key=lambda item: (item[0], item[1]))[1] if eligible else 0.0


def select_weight_table(predictions, candidates=None, min_segment_rows=1000,
                        min_stable_folds=3, max_fold_degradation=.005):
    required = {'origin', 'target', 'lightgbm_prediction', 'xgboost_prediction',
                'gate_probability', '预测距离'}
    if not required.issubset(predictions):
        raise ValueError(f'Missing ensemble columns: {required - set(predictions)}')
    candidates = np.arange(0, 1.01, .1) if candidates is None else candidates
    table = {'global': _best_weight(predictions, candidates,
                                    max_fold_degradation, min_stable_folds),
             'horizons': {}, 'bands': {}}
    for horizon, part in predictions.groupby('预测距离', observed=True):
        if len(part) >= min_segment_rows and part['origin'].nunique() >= min_stable_folds:
            table['horizons'][str(int(horizon))] = _best_weight(
                part.reset_index(drop=True), candidates,
                max_fold_degradation, min_stable_folds)
    work = predictions.copy()
    work['_band'] = probability_band(work['gate_probability'])
    for (horizon, band), part in work.groupby(['预测距离', '_band'], observed=True):
        if len(part) >= min_segment_rows and part['origin'].nunique() >= min_stable_folds:
            table['bands'][f'{int(horizon)}|{band}'] = _best_weight(
                part.reset_index(drop=True), candidates,
                max_fold_degradation, min_stable_folds)
    return table


def predict_tree_ensemble(frame, model_dir, return_components=False):
    model_dir = Path(model_dir)
    metadata = json.loads((model_dir / 'metadata.json').read_text(encoding='utf-8'))
    if metadata.get('model_type') != 'lightgbm_xgboost_ensemble':
        raise ValueError('Model directory is not a LightGBM XGBoost ensemble')
    validate_supported_horizons(frame, metadata['supported_horizons'])
    features = metadata['features']
    lightgbm_x, _ = encode(frame, features, metadata['lightgbm_categories'])
    base = np.maximum(0, lgb.Booster(
        model_file=str(model_dir / 'base_model.txt')).predict(lightgbm_x))
    expert = np.maximum(0, lgb.Booster(
        model_file=str(model_dir / 'expert_model.txt')).predict(lightgbm_x))
    gate = np.clip(lgb.Booster(
        model_file=str(model_dir / 'gate_model.txt')).predict(lightgbm_x), 0, 1)
    expert_blend = metadata['expert_blend']
    lightgbm_prediction = blend_expert(
        base, expert, gate, expert_blend['strength'], expert_blend['power'])
    xgboost_x, _ = encode_xgboost(
        frame, features, metadata['xgboost_categories'])
    xgboost_model = xgb.XGBRegressor()
    xgboost_model.load_model(model_dir / 'xgboost_model.json')
    xgboost_prediction = np.maximum(0, xgboost_model.predict(xgboost_x))
    weights = lookup_weights(frame, gate, metadata['weight_table'])
    prediction = blend_predictions(lightgbm_prediction, xgboost_prediction, weights)
    if return_components:
        return {'prediction': prediction, 'lightgbm_prediction': lightgbm_prediction,
                'xgboost_prediction': xgboost_prediction,
                'gate_probability': gate, 'xgboost_weight': weights}
    return prediction
