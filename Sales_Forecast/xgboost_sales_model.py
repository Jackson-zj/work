"""XGBoost feature encoding and saved-model inference."""
import json
from pathlib import Path

import numpy as np
import pandas as pd
import xgboost as xgb

from sales_model import validate_supported_horizons


def encode_xgboost(frame, features, schema=None):
    """Encode categories as stable numeric codes and preserve numeric missing values."""
    x = frame.loc[:, features].copy()
    if schema is None:
        schema = {
            column: sorted(x[column].dropna().astype(str).unique().tolist())
            for column in features
            if not pd.api.types.is_numeric_dtype(x[column])
        }
    for column in features:
        if column in schema:
            categories = pd.Categorical(
                x[column].astype('string'), categories=schema[column]
            )
            codes = categories.codes.astype('float32')
            codes[codes < 0] = np.nan
            x[column] = codes
        else:
            x[column] = pd.to_numeric(x[column], errors='raise').replace(
                [np.inf, -np.inf], np.nan
            ).astype('float32')
    return x, schema


def predict_xgboost(frame, model_dir):
    """Predict with a saved unified XGBoost model."""
    model_dir = Path(model_dir)
    metadata = json.loads(
        (model_dir / 'metadata.json').read_text(encoding='utf-8')
    )
    if metadata.get('model_type') != 'xgboost_unified_horizon':
        raise ValueError('Model directory is not an XGBoost unified-horizon model')
    validate_supported_horizons(frame, metadata['supported_horizons'])
    x, _ = encode_xgboost(
        frame, metadata['features'], metadata['categories']
    )
    model = xgb.XGBRegressor()
    model.load_model(model_dir / 'model.json')
    return np.maximum(0, model.predict(x))
