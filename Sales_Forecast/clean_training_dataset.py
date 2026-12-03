"""Exclude rows whose current inventory AND six sales lags are each zero or empty.

The original datasets are never edited. Empty cells qualify for removal like zeros.
Run: python clean_training_dataset.py
"""
import csv
import hashlib
import json
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / 'outputs/sales_training_202401_202608'
OUTPUT = ROOT / 'outputs/sales_training_202401_202608_cleaned'
FIELDS = ['当前月库存', '近一月销量', '前两月销量', '前三月销量',
          '前四月销量', '前五月销量', '前六月销量']


def should_remove(values):
    return all(value.strip() == '' or float(value) == 0 for value in values)


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def clean_one(name):
    source = SOURCE / name
    target = OUTPUT / name.replace('.csv', '_cleaned.csv')
    before = digest(source)
    stats = dict(source_rows=0, removed_rows=0, retained_rows=0,
                 retained_with_missing_filter_fields=0,
                 removed_zero_labels=0, removed_positive_labels=0,
                 retained_zero_labels=0)
    with source.open(encoding='utf-8-sig', newline='') as sf, target.open('w', encoding='utf-8-sig', newline='') as tf:
        reader, writer = csv.reader(sf), csv.writer(tf)
        headers = next(reader)
        writer.writerow(headers)
        indexes = [headers.index(field) for field in FIELDS]
        label_index = headers.index('目标月销量') if '目标月销量' in headers else None
        for row in reader:
            assert len(row) == len(headers)
            stats['source_rows'] += 1
            values = [row[i] for i in indexes]
            if should_remove(values):
                stats['removed_rows'] += 1
                if label_index is not None:
                    label = float(row[label_index])
                    stats['removed_zero_labels'] += label == 0
                    stats['removed_positive_labels'] += label > 0
                continue
            writer.writerow(row)
            stats['retained_rows'] += 1
            stats['retained_with_missing_filter_fields'] += any(v.strip() == '' for v in values)
            if label_index is not None:
                stats['retained_zero_labels'] += float(row[label_index]) == 0
    # Independent predicate (Decimal) and complete saved-row comparison.
    checked_retained = checked_removed = 0
    with source.open(encoding='utf-8-sig', newline='') as sf, target.open(encoding='utf-8-sig', newline='') as tf:
        original, cleaned = csv.reader(sf), csv.reader(tf)
        assert next(original) == next(cleaned) == headers
        for row in original:
            cells = [row[i] for i in indexes]
            remove = all(c.strip() == '' or Decimal(c) == Decimal(0) for c in cells)
            if remove:
                checked_removed += 1
            else:
                assert next(cleaned, None) == row, 'Saved row changed or out of order'
                checked_retained += 1
        assert next(cleaned, None) is None, 'Unexpected extra output rows'
    assert checked_removed == stats['removed_rows']
    assert checked_retained == stats['retained_rows']
    assert stats['source_rows'] == checked_removed + checked_retained
    assert digest(source) == before, 'Original file changed'
    stats.update(source=str(source), output=str(target), columns=len(headers),
                 source_sha256=before, output_sha256=digest(target),
                 removed_fraction=stats['removed_rows'] / stats['source_rows'],
                 verification='passed: all rows checked; original file hash unchanged')
    if label_index is not None:
        stats['retained_zero_label_fraction'] = stats['retained_zero_labels'] / stats['retained_rows'] if stats['retained_rows'] else None
    print(json.dumps({k: v for k, v in stats.items() if k not in ('source_sha256', 'output_sha256')}, ensure_ascii=False), flush=True)
    return stats


def main():
    # Boundary checks: all-zero, missing, nonzero, negative, and mixed numeric formats.
    assert should_remove(['0'] * 7)
    assert should_remove(['0.0', '-0', '0', '0.00', '0e0', '0', '0'])
    assert should_remove([''] + ['0'] * 6)
    assert should_remove(['0', '', '0', '0', '0', '0', '0'])
    assert should_remove([''] * 7)
    assert not should_remove(['', '', '2', '', '0', '', ''])
    assert not should_remove(['1'] + ['0'] * 6)
    assert not should_remove(['0', '1', '-1', '0', '0', '0', '0'])
    OUTPUT.mkdir(parents=True, exist_ok=True)
    results = {name: clean_one(name) for name in ('training.csv', 'features.csv')}
    report = dict(rule='当前月库存为 0 或空，且近一月、前两月、前三月、前四月、前五月、前六月销量每列均为 0 或空时删除',
                  missing_values='空值和零值均满足删除条件；七个筛选字段中任意一个为非零值则保留。保留行的空值仍保持为空，不改写成 0',
                  label_usage='不使用目标月销量决定删除与否', results=results)
    (OUTPUT / 'cleaning_report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    lines = ['# 清洗后的销量数据', '', report['rule'], '', report['missing_values'] + '。',
             '只使用当前月及历史特征筛选，不使用目标月销量。原文件保持不变；输出保留原列顺序、数值、空值和行顺序。', '',
             '| 文件 | 原始行数 | 删除行数 | 保留行数 | 列数 |', '|---|---:|---:|---:|---:|']
    for name, s in results.items():
        lines.append(f"| {Path(s['output']).name} | {s['source_rows']:,} | {s['removed_rows']:,} | {s['retained_rows']:,} | {s['columns']} |")
    t = results['training.csv']
    lines += ['', f"清洗后训练集零销量标签占比：{t['retained_zero_label_fraction']:.1%}。",
              f"删除样本中，目标销量为 0 的有 {t['removed_zero_labels']:,} 行，目标销量大于 0 的有 {t['removed_positive_labels']:,} 行；均按用户指定的历史和库存条件删除。", '',
              '核验：用独立 Decimal 比较重新判定全部原始行，并逐行比较保存后的文件；删除条件、剩余记录、字段及行序全部通过，原文件 SHA-256 未改变。', '',
              '复现：`python clean_training_dataset.py`。完整统计及校验值见 cleaning_report.json。']
    (OUTPUT / 'README.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
