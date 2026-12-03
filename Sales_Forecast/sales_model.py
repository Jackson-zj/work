"""Shared feature contract, temporal splitting, metrics and inference."""
import json
from pathlib import Path
import numpy as np
import pandas as pd

TARGET = '目标月销量'
EXCLUDED = {'asin', 'sku', '自定义sku', '当前年月', TARGET}
HORIZON_GROUPS = {
    'horizon_1_2': (1, 2),
    'horizon_3': (3,),
}


def horizon_group(value):
    if isinstance(value, (bool, np.bool_)) or not isinstance(value, (int, np.integer)):
        raise ValueError(f'Prediction horizon must be an integer in 1..3: {value!r}')
    for name, horizons in HORIZON_GROUPS.items():
        if int(value) in horizons:
            return name
    raise ValueError(f'Prediction horizon must be an integer in 1..3: {value!r}')


def route_horizons(frame):
    if '预测距离' not in frame:
        raise ValueError('Missing column: 预测距离')
    routed = {name: [] for name in HORIZON_GROUPS}
    for position, value in enumerate(frame['预测距离'].tolist()):
        routed[horizon_group(value)].append(position)
    return routed


def validate_supported_horizons(frame, supported_horizons):
    if '预测距离' not in frame:
        raise ValueError('Missing column: 预测距离')
    supported = tuple(int(value) for value in supported_horizons)
    values = pd.to_numeric(frame['预测距离'], errors='raise')
    if not values.isin(supported).all():
        bounds = f'{min(supported)}..{max(supported)}'
        raise ValueError(f'Prediction horizon must be an integer in {bounds}')


def prepare(frame):
    d = frame.copy()
    required = {'当前年月','目标月','预测距离',TARGET}
    if not required.issubset(d):
        raise ValueError(f'Missing columns: {required-set(d)}')
    y = pd.to_numeric(d[TARGET], errors='raise')
    if not np.isfinite(y).all() or (y < 0).any():
        raise ValueError('Labels must be finite and nonnegative')
    features = [c for c in d if c not in EXCLUDED]
    d['_current'] = pd.PeriodIndex(d['当前年月'], freq='M').asi8
    h = pd.to_numeric(d['预测距离'], errors='raise')
    if not h.isin(range(1,7)).all():
        raise ValueError('Horizon must be an integer in 1..6')
    d['_target'] = d['_current'] + h.astype(int)
    expected_month = pd.PeriodIndex.from_ordinals(d['_target'].to_numpy(), freq='M').month
    if not np.array_equal(expected_month, d['目标月'].to_numpy()):
        raise ValueError('Target calendar month disagrees with horizon')
    return d, features


def split_at(d, cutoff):
    ordinal = pd.Period(cutoff, freq='M').ordinal
    train = d.loc[d['_target'] <= ordinal]
    valid = d.loc[d['_current'] == ordinal]
    return train, valid


def encode(d, features, schema=None):
    x = d.loc[:, features].copy()
    if schema is None:
        schema = {c: sorted(x[c].dropna().astype(str).unique().tolist())
                  for c in features if not pd.api.types.is_numeric_dtype(x[c])}
    for c in features:
        if c in schema:
            x[c] = pd.Categorical(x[c].astype('string'), categories=schema[c])
        else:
            x[c] = pd.to_numeric(x[c], errors='raise').replace([np.inf,-np.inf],np.nan)
    return x, schema


def metrics(y, pred):
    y = np.asarray(y, dtype=float)
    p = np.maximum(0, np.asarray(pred, dtype=float))
    if not len(y) or not np.isfinite(p).all():
        raise ValueError('Metrics require nonempty finite predictions')
    error = p-y
    total = float(y.sum())
    return dict(n=len(y), actual_total=total, predicted_total=float(p.sum()),
                mae=float(np.abs(error).mean()), rmse=float(np.sqrt(np.mean(error**2))),
                wape=float(np.abs(error).sum()/total) if total else None,
                bias=float(error.sum()/total) if total else None)


def predict(frame, model_dir):
    import lightgbm as lgb
    model_dir = Path(model_dir)
    meta = json.loads((model_dir/'metadata.json').read_text(encoding='utf-8'))
    if meta.get('supported_horizons'):
        validate_supported_horizons(frame, meta['supported_horizons'])
    x, _ = encode(frame, meta['features'], meta['categories'])
    model = lgb.Booster(model_file=str(model_dir/'model.txt'))
    return np.maximum(0, model.predict(x, num_threads=8))


def predict_grouped(frame, model_dir):
    model_dir = Path(model_dir)
    meta = json.loads((model_dir/'metadata.json').read_text(encoding='utf-8'))
    if meta.get('model_type') != 'horizon_grouped':
        raise ValueError('Model directory is not a horizon-grouped model')
    result = np.empty(len(frame), dtype=float)
    for name, positions in route_horizons(frame).items():
        if not positions:
            continue
        group = meta['groups'].get(name)
        if group is None or tuple(group['horizons']) != HORIZON_GROUPS[name]:
            raise ValueError(f'Invalid group metadata: {name}')
        result[positions] = predict(frame.iloc[positions], model_dir/group['path'])
    return result


def predict_two_stage(frame, model_dir, return_components=False):
    import lightgbm as lgb
    model_dir = Path(model_dir)
    meta = json.loads((model_dir/'metadata.json').read_text(encoding='utf-8'))
    if meta.get('model_type') != 'two_stage':
        raise ValueError('Model directory is not a two-stage model')
    validate_supported_horizons(frame, meta['supported_horizons'])
    x, _ = encode(frame, meta['features'], meta['categories'])
    probability = np.clip(lgb.Booster(model_file=str(model_dir/'classifier.txt')).predict(x), 0, 1)
    conditional = np.maximum(0, lgb.Booster(model_file=str(model_dir/'positive_regressor.txt')).predict(x))
    result = probability * conditional
    return (result, probability, conditional) if return_components else result
