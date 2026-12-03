"""Extract and audit monthly raw-source returns, advertising and storage fields."""

import argparse
import collections
import json
import math
import re
from pathlib import Path

import openpyxl
import pandas as pd

from build_training_dataset import MONTHS, read_source

LABELS = {'退货数量': 'returns', '广告费用（本位币）': 'ads', '月仓储费用（本位币）': 'storage'}


def extra_column_map(top, bottom):
    mapped = {kind: {} for kind in LABELS.values()}
    year = kind = None
    for i, (a, b) in enumerate(zip(top, bottom)):
        if a is not None:
            match = re.fullmatch(r'(20\d{2})年(.+)', str(a).strip())
            year, kind = (int(match[1]), LABELS.get(match[2])) if match else (None, None)
        month = re.fullmatch(r'(\d{1,2})月', str(b).strip()) if b is not None else None
        if year and kind and month:
            ym = f'{year}-{int(month[1]):02}'
            if ym in MONTHS:
                if ym in mapped[kind]:
                    raise ValueError(f'Duplicate {kind} {ym}')
                mapped[kind][ym] = i
    return mapped


def sum_nullable(values):
    known = [v for v in values if v is not None and pd.notna(v)]
    return sum(known) if known else None


def extract_monthly_extra(source):
    records, _, _, _ = read_source(source)
    accepted = {r['source_row']: r for r in records}
    wb = openpyxl.load_workbook(source, read_only=True, data_only=True)
    sheet = next(s for s in wb if s.title.strip() == '2021-2026年')
    iterator = sheet.iter_rows(values_only=True)
    top, bottom = next(iterator), next(iterator)
    columns = extra_column_map(top, bottom)
    if any(set(mapping) != set(MONTHS) for mapping in columns.values()):
        raise ValueError('Incomplete monthly extra columns')
    grouped = collections.defaultdict(list)
    invalid = collections.Counter()
    for line, values in enumerate(iterator, 3):
        record = accepted.get(line)
        if record is None:
            continue
        key = (record['asin'], record['sku'], record['site'])
        currency = record['currency']
        for ym in MONTHS:
            entry = {}
            for kind in columns:
                value = values[columns[kind][ym]]
                if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                    if value is not None:
                        invalid[kind] += 1
                    value = None
                entry[kind] = value
            grouped[key, ym].append((currency, entry))
    wb.close()
    rows = []
    for ((asin, sku, site), ym), members in grouped.items():
        currencies = {currency for currency, _ in members}
        row = {'asin': asin, '自定义sku': sku, '站点': site, '年月': ym}
        for kind in columns:
            vals = [entry[kind] for _, entry in members]
            row[kind] = sum_nullable(vals) if kind == 'returns' or len(currencies) == 1 else None
        rows.append(row)
    result = pd.DataFrame(rows)
    audit = {'source_rows': len(records), 'product_months': len(result),
             'invalid_values': dict(invalid),
             'missing_fraction': {kind: float(result[kind].isna().mean()) for kind in columns},
             'column_counts': {kind: len(mapping) for kind, mapping in columns.items()}}
    return result, audit


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source')
    parser.add_argument('--output', default='outputs/raw_extra_20260922')
    args = parser.parse_args()
    source = Path(args.source) if args.source else next(p for p in Path('data').glob('*.xlsx') if not p.name.startswith('~$'))
    output = Path(args.output)
    if output.exists() and any(output.iterdir()):
        raise ValueError('Output directory is not empty')
    monthly, audit = extract_monthly_extra(source)
    output.mkdir(parents=True)
    monthly.to_csv(output/'monthly_extra.csv', index=False, encoding='utf-8-sig')
    (output/'audit.json').write_text(json.dumps(audit, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(audit, ensure_ascii=False, indent=2), flush=True)


if __name__ == '__main__':
    main()
