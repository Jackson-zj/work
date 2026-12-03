"""Soft-gated high-velocity expert model metrics, selection and inference."""

import json
from pathlib import Path

import lightgbm as lgb
import numpy as np
import pandas as pd

from sales_model import TARGET, encode, metrics, validate_supported_horizons


def blend_predictions(base, expert, probability, strength, power):
    base = np.maximum(0, np.asarray(base, dtype=float))
    expert = np.maximum(0, np.asarray(expert, dtype=float))
    probability = np.clip(np.asarray(probability, dtype=float), 0, 1)
    if base.shape != expert.shape or base.shape != probability.shape:
        raise ValueError('Base, expert and gate predictions must have the same shape')
    if not 0 <= strength <= 1 or power <= 0:
        raise ValueError('Blend strength must be in 0..1 and power must be positive')
    if not all(np.isfinite(values).all() for values in (base, expert, probability)):
        raise ValueError('Expert predictions must be finite')
    weight = float(strength) * probability ** float(power)
    return np.maximum(0, base * (1 - weight) + expert * weight)


def business_metrics(actual, prediction):
    actual = pd.Series(actual).reset_index(drop=True)
    prediction = np.asarray(prediction, dtype=float)
    result = {'overall': metrics(actual, prediction)}
    bands = {
        'sales_21_plus': actual > 20,
        'sales_101_plus': actual > 100,
        'sales_1_20': actual.between(1, 20),
        'sales_zero': actual == 0,
    }
    for name, mask in bands.items():
        result[name] = (metrics(actual[mask], prediction[mask.to_numpy()])
                        if mask.any() else None)
    return result


def select_blend(predictions, strengths=(0, .25, .5, .75, 1),
                 powers=(.5, 1, 2), max_total_wape_degradation=.005,
                 min_improved_folds=3):
    required = {'origin', 'target', 'base_prediction',
                'expert_prediction', 'gate_probability'}
    if not required.issubset(predictions):
        raise ValueError(f'Missing blend columns: {required - set(predictions)}')
    baseline = business_metrics(predictions['target'], predictions['base_prediction'])
    options = []
    for strength in strengths:
        for power in powers:
            if float(strength) == 0 and float(power) != float(powers[0]):
                continue
            blended = blend_predictions(
                predictions['base_prediction'], predictions['expert_prediction'],
                predictions['gate_probability'], float(strength), float(power))
            report = business_metrics(predictions['target'], blended)
            improved = 0
            fold_metrics = {}
            for origin, positions in predictions.groupby('origin').groups.items():
                part = predictions.loc[positions]
                base_report = business_metrics(part['target'], part['base_prediction'])
                candidate_report = business_metrics(part['target'], blended[predictions.index.get_indexer(positions)])
                fold_metrics[str(origin)] = candidate_report
                if (candidate_report['sales_21_plus'] is not None and
                        candidate_report['sales_21_plus']['wape'] <
                        base_report['sales_21_plus']['wape']):
                    improved += 1
            eligible = (
                report['overall']['wape'] <=
                baseline['overall']['wape'] + max_total_wape_degradation and
                (float(strength) == 0 or improved >= min_improved_folds))
            high = report['sales_21_plus']
            score = high['wape'] + .20 * abs(high['bias'])
            options.append(dict(strength=float(strength), power=float(power),
                                score=float(score), eligible=bool(eligible),
                                improved_folds=improved, metrics=report,
                                folds=fold_metrics))
    eligible_options = [option for option in options if option['eligible']]
    if not eligible_options:
        raise ValueError('No blend candidate satisfies release guardrails')
    selected = min(eligible_options, key=lambda option: option['score']).copy()
    selected['baseline_metrics'] = baseline
    selected['options'] = options
    return selected


def predict_high_velocity_expert(frame, model_dir, return_components=False):
    model_dir = Path(model_dir)
    metadata = json.loads((model_dir / 'metadata.json').read_text(encoding='utf-8'))
    if metadata.get('model_type') != 'high_velocity_expert':
        raise ValueError('Model directory is not a high-velocity expert model')
    validate_supported_horizons(frame, metadata['supported_horizons'])
    x, _ = encode(frame, metadata['features'], metadata['categories'])
    base = np.maximum(0, lgb.Booster(
        model_file=str(model_dir / 'base_model.txt')).predict(x))
    expert = np.maximum(0, lgb.Booster(
        model_file=str(model_dir / 'expert_model.txt')).predict(x))
    probability = np.clip(lgb.Booster(
        model_file=str(model_dir / 'gate_model.txt')).predict(x), 0, 1)
    blend = metadata['blend']
    prediction = blend_predictions(base, expert, probability,
                                   blend['strength'], blend['power'])
    return ((prediction, base, expert, probability)
            if return_components else prediction)
