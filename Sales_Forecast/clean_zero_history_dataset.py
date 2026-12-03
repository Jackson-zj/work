"""Second-pass cleaning: exclude six zero-or-empty sales lags regardless of stock."""
import json
from pathlib import Path

import clean_training_dataset as cleaning


def main():
    cleaning.SOURCE = cleaning.ROOT / 'outputs/sales_training_202401_202608_cleaned'
    cleaning.OUTPUT = cleaning.ROOT / 'outputs/sales_training_202401_202608_cleaned_v2'
    cleaning.FIELDS = ['近一月销量', '前两月销量', '前三月销量',
                       '前四月销量', '前五月销量', '前六月销量']
    assert cleaning.should_remove(['0'] * 6)
    assert cleaning.should_remove(['0', '', '0', '', '0', ''])
    assert cleaning.should_remove([''] * 6)
    assert not cleaning.should_remove(['0', '', '1', '', '', ''])
    assert not cleaning.should_remove(['0', '', '-1', '', '', ''])
    cleaning.OUTPUT.mkdir(parents=True, exist_ok=True)
    results = {}
    for stem in ('training', 'features'):
        stats = cleaning.clean_one(stem + '_cleaned.csv')
        destination = cleaning.OUTPUT / (stem + '_cleaned_v2.csv')
        Path(stats['output']).replace(destination)
        stats['output'] = str(destination)
        assert cleaning.digest(destination) == stats['output_sha256']
        results[stem] = stats
    report = dict(rule='六个月销量每列均为 0 或空时删除，与库存无关',
                  fields=cleaning.FIELDS,
                  missing_values='沿用上一轮：筛选时空值和 0 等效，保留记录的空值不改写',
                  source='上一版清洗结果；原始数据与上一版副本均保留',
                  label_usage='不使用目标月销量筛选', results=results)
    (cleaning.OUTPUT / 'cleaning_report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    lines = ['# 第二轮清洗：六个月无非零销量', '', report['rule'] + '。', '',
             report['missing_values'] + '。', report['source'] + '。',
             '六个月指近一月销量至前六月销量，即当前年月及此前五个月。', '',
             '| 文件 | 上一版行数 | 本次删除 | 新副本行数 |', '|---|---:|---:|---:|']
    for stats in results.values():
        lines.append(f"| {Path(stats['output']).name} | {stats['source_rows']:,} | {stats['removed_rows']:,} | {stats['retained_rows']:,} |")
    t = results['training']
    lines += ['', f"训练集零销量标签占比：{t['retained_zero_label_fraction']:.1%}。",
              f"本次删除的训练样本中，{t['removed_positive_labels']:,} 行目标月销量大于 0；严格按历史条件筛选，不使用未来标签决定保留与否。", '',
              '全部记录已采用独立 Decimal 判定复核；保留行逐字段、逐行序与上一版一致，上一版源文件哈希未改变。', '',
              '复现：`python clean_zero_history_dataset.py`。']
    (cleaning.OUTPUT / 'README.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
