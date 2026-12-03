"""Independently verify saved CSVs against extracted source rows (no builder helpers)."""
import collections
import argparse
import csv
import datetime as dt
import hashlib
import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OUT = ROOT / 'outputs/sales_training_202401_202608'
NAMES = ['asin', '自定义sku', '类目', '站点', '当前年月', '目标月', '预测距离',
         '产品年龄', '近一月销量', '前两月销量', '前三月销量', '前四月销量',
         '前五月销量', '前六月销量', '近三月平均销量', '近六月平均销量', '币种', '当前价格', '当前月库存']


class CsvDigest:
    """Recreate pre-inventory CSV bytes without storing a second large copy."""
    def __init__(self):
        self.digest = hashlib.sha256(b'\xef\xbb\xbf')

    def write(self, text):
        self.digest.update(text.encode('utf-8'))
        return len(text)


def equal_number(actual, expected):
    if expected is None:
        assert actual == '', (actual, expected)
    else:
        assert actual != '' and math.isclose(float(actual), expected, rel_tol=1e-12, abs_tol=1e-9), (actual, expected)


def verify():
    source = json.loads((OUT / 'accepted_source_rows.json').read_text(encoding='utf-8'))
    audit = json.loads((OUT / 'quality_report.json').read_text(encoding='utf-8'))
    groups = collections.defaultdict(list)
    for r in source:
        groups[(r['asin'], r['sku'], r['site'])].append(r)
    assert len(groups) == audit['product_groups']
    expected = {}
    for key, rows in groups.items():
        sales = []
        amounts = []
        inventory = []
        currencies = {r['currency'] for r in rows}
        currency = next(iter(currencies)) if len(currencies) == 1 and '' not in currencies else ''
        for i in range(32):
            observed = [r['sales'][i] for r in rows if r['sales'][i] is not None]
            sales.append(sum(observed) if observed else None)
            stocks = [r['inventory'][i] for r in rows if r['inventory'][i] is not None]
            inventory.append(sum(stocks) if stocks else None)
            av = [r['amounts'][i] for r in rows]
            amounts.append(sum(av) if currency and all(v is not None for v in av) else None)
        launch = min((r['launch'] for r in rows if r['launch']), default=None)
        categories = collections.Counter(r['category'] for r in rows)
        expected[key] = dict(sales=sales, amounts=amounts, inventory=inventory, currency=currency, launch=launch,
                             category=max(categories, key=categories.get), members=rows)
    monthly_count = 0
    with (OUT / 'monthly_merged.csv').open(encoding='utf-8-sig', newline='') as f:
        for row in csv.DictReader(f):
            key = row['asin'], row['自定义sku'], row['站点']
            p = expected[key]
            year, month = map(int, row['年月'].split('-'))
            i = (year - 2024) * 12 + month - 1
            equal_number(row['销量'], p['sales'][i])
            equal_number(row['销售额'], p['amounts'][i])
            equal_number(row['月末库存'], p['inventory'][i])
            assert int(row['库存缺失来源行数']) == sum(r['inventory'][i] is None for r in p['members'])
            assert row['类目'] == p['category']
            assert row['币种'] == p['currency']
            assert row['上架日期'] == (p['launch'] or '')
            assert int(row['来源行数']) == len(p['members'])
            assert int(row['销量缺失来源行数']) == sum(r['sales'][i] is None for r in p['members'])
            monthly_count += 1
    assert monthly_count == len(groups) * 32
    counts = collections.Counter()
    previous = None
    per_group = collections.Counter()
    old_features, old_training = CsvDigest(), CsvDigest()
    fw, tw = csv.writer(old_features), csv.writer(old_training)
    fw.writerow(NAMES[:18])
    tw.writerow(NAMES[:18] + ['目标月销量'])
    with (OUT / 'features.csv').open(encoding='utf-8-sig', newline='') as ff, (OUT / 'training.csv').open(encoding='utf-8-sig', newline='') as tf:
        features, training = csv.reader(ff), csv.reader(tf)
        assert next(features) == NAMES
        assert next(training) == NAMES + ['目标月销量']
        for r in features:
            assert len(r) == 19
            fw.writerow(r[:18])
            key = r[0], r[1], r[3]
            p = expected[key]
            year, month = map(int, r[4].split('-'))
            i = (year - 2024) * 12 + month - 1
            h = int(r[6])
            assert 0 <= i < 32 and 1 <= h <= 6
            unique = (*key, r[4], h)
            assert previous is None or previous < unique, ('Duplicate/out-of-order', unique)
            previous = unique
            assert int(r[5]) == (month + h - 1) % 12 + 1
            assert r[2] == p['category'] and r[16] == p['currency']
            if p['launch']:
                launch = dt.date.fromisoformat(p['launch'])
                age = (year - launch.year) * 12 + month - launch.month
                assert age >= 0
                equal_number(r[7], age)
            else:
                assert r[7] == ''
            for lag in range(6):
                equal_number(r[8 + lag], p['sales'][i - lag] if i >= lag else None)
            for window, col in ((3, 14), (6, 15)):
                values = p['sales'][i - window + 1:i + 1] if i >= window - 1 else []
                mean = sum(values) / window if len(values) == window and None not in values else None
                equal_number(r[col], mean)
            sales, amount = p['sales'][i], p['amounts'][i]
            price = amount / sales if sales is not None and sales > 0 and amount is not None and amount >= 0 and p['currency'] else None
            equal_number(r[17], price)
            equal_number(r[18], p['inventory'][i])
            label = p['sales'][i + h] if i + h < 32 else None
            if label is not None:
                tr = next(training)
                assert len(tr) == 20 and tr[:19] == r
                equal_number(tr[19], label)
                tw.writerow(tr[:18] + [tr[19]])
                counts['training_rows_verified'] += 1
            counts['feature_rows_verified'] += 1
            per_group[key] += 1
            if counts['feature_rows_verified'] % 500000 == 0:
                print(f"Verified {counts['feature_rows_verified']} feature rows", flush=True)
        assert next(training, None) is None
    for key, p in expected.items():
        start = 0
        if p['launch']:
            launch = dt.date.fromisoformat(p['launch'])
            start = max(0, (launch.year - 2024) * 12 + launch.month - 1)
        assert per_group[key] == max(0, 32 - start) * 6
    assert counts['feature_rows_verified'] == audit['features']['rows']
    assert counts['training_rows_verified'] == audit['training']['rows']
    with (OUT / 'source_mapping.csv').open(encoding='utf-8-sig', newline='') as f:
        mapped = list(csv.DictReader(f))
    assert len(mapped) == len(source)
    assert {int(r['源表行号']) for r in mapped} == {r['source_row'] for r in source}
    with (OUT / 'skipped_source_rows.csv').open(encoding='utf-8-sig', newline='') as f:
        rejected = list(csv.DictReader(f))
    assert len(rejected) == audit['rejected_rows']
    assert not {int(r['源表行号']) for r in rejected} & {r['source_row'] for r in source}
    assert len(source) + len(rejected) == audit['counts']['nonblank_source_rows']
    with (OUT / 'sales_reconciliation.csv').open(encoding='utf-8-sig', newline='') as f:
        rec = list(csv.DictReader(f))
    assert len(rec) == 96 and all(float(r['差额']) == 0 for r in rec)
    with (OUT / 'inventory_reconciliation.csv').open(encoding='utf-8-sig', newline='') as f:
        stock_rec = list(csv.DictReader(f))
    assert len(stock_rec) == 96 and all(abs(float(r['差额'])) <= 1e-8 for r in stock_rec)
    for row in stock_rec:
        year, month = map(int, row['年月'].split('-'))
        i = (year - 2024) * 12 + month - 1
        total = sum(r['inventory'][i] or 0 for r in source if r['site'] == row['站点'])
        equal_number(row['有效源行月末库存合计'], total)
        equal_number(row['合并后月末库存合计'], total)
    baseline_path = OUT / 'pre_inventory_hashes.json'
    preservation = 'not_requested'
    if baseline_path.exists():
        baseline = json.loads(baseline_path.read_text(encoding='utf-8'))
        assert old_features.digest.hexdigest() == baseline['features.csv'], 'Original feature values or rows changed'
        assert old_training.digest.hexdigest() == baseline['training.csv'], 'Original training values, labels or rows changed'
        preservation = 'passed: original CSV bytes match after removing inventory column'
    result = dict(status='passed', **counts, monthly_rows_verified=monthly_count,
                  accepted_source_rows=len(source), rejected_source_rows=len(rejected),
                  unique_product_groups=len(groups), reconciliation_checks=96,
                  inventory_reconciliation_checks=96, original_data_preservation=preservation,
                  max_inventory_reconciliation_difference=max(abs(float(r['差额'])) for r in stock_rec),
                  verification='All saved feature rows and training labels independently recalculated from extracted source rows.')
    (OUT / 'verification.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=OUT)
    OUT = parser.parse_args().output
    verify()
