"""Build a versioned, origin-safe 1-3 month feature dataset from audited monthly CSVs."""

import argparse
import json
from pathlib import Path

import pandas as pd

from historical_features import augment_asof


def build_dataset(training, monthly, extra):
    data = training.loc[training['预测距离'].isin((1, 2, 3))].copy()
    joined = monthly.merge(extra, on=['asin', '自定义sku', '站点', '年月'],
                           how='left', validate='one_to_one')
    return augment_asof(data, joined)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--training', default='data/training_cleaned.csv')
    parser.add_argument('--monthly', default='outputs/sales_training_202401_202608/monthly_merged.csv')
    parser.add_argument('--extra', default='outputs/raw_extra_20260922/monthly_extra.csv')
    parser.add_argument('--output', default='outputs/feature_training_1_3_20260922/training.csv')
    args = parser.parse_args()
    output = Path(args.output)
    if output.exists():
        raise ValueError('Output exists; select a new versioned path')
    dtype = {'asin': str, '自定义sku': str}
    training = pd.read_csv(args.training, dtype=dtype)
    monthly = pd.read_csv(args.monthly, dtype=dtype)
    extra = pd.read_csv(args.extra, dtype=dtype)
    result = build_dataset(training, monthly, extra)
    output.parent.mkdir(parents=True, exist_ok=True)
    result.to_csv(output, index=False, encoding='utf-8-sig')
    manifest = {'rows': len(result), 'columns': result.columns.tolist(),
                'training': args.training, 'monthly': args.monthly, 'extra': args.extra}
    (output.parent/'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    print(f'Saved {len(result)} rows, {len(result.columns)} columns: {output}')


if __name__ == '__main__':
    main()
