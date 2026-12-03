"""Build monthly sales training CSVs from the approved comparison workbook.

Run: python build_training_dataset.py
The source workbook is read-only. Outputs are UTF-8 BOM CSV and UTF-8 JSON/Markdown.
"""
import argparse
import collections
import csv
import datetime as dt
import hashlib
import json
import math
import re
from pathlib import Path

import openpyxl
from openpyxl.utils import get_column_letter
from openpyxl.utils.datetime import from_excel

ROOT = Path(__file__).resolve().parent
MONTHS = [f'{year}-{month:02}' for year in (2024, 2025, 2026)
          for month in range(1, 9 if year == 2026 else 13)]
HEADERS = ['asin', '自定义sku', '类目', '站点', '当前年月', '目标月', '预测距离',
           '产品年龄', '近一月销量', '前两月销量', '前三月销量', '前四月销量',
           '前五月销量', '前六月销量', '近三月平均销量', '近六月平均销量', '币种', '当前价格', '当前月库存']


def clean(value):
    return '' if value is None else str(value).strip()


def sum_sales(values):
    known = [v for v in values if v is not None]
    return sum(known) if known else None


def resolve_site(shop, currency):
    shop = clean(shop).replace('：', ':')
    country = shop.rsplit(':', 1)[-1].strip().upper() if ':' in shop else ''
    if re.fullmatch(r'[A-Z]{2}', country):
        return (country if country in ('US', 'UK') else 'DE'), 'country'
    site = {'EUR': 'DE', 'GBP': 'UK', 'USD': 'US'}.get(clean(currency).upper())
    return site, 'currency' if site else 'unresolved'


def parse_launch(value):
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    if isinstance(value, (int, float)) and 20000 <= value <= 70000:
        return from_excel(value).date()
    text = clean(value)
    match = re.fullmatch(r'(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})(?:日)?(?:[ T]00:00:00)?', text)
    if match:
        try:
            return dt.date(*map(int, match.groups()))
        except ValueError:
            pass
    return None


def aggregate(records):
    buckets = collections.defaultdict(list)
    for r in records:
        buckets[(r['asin'], r['sku'], r['site'])].append(r)
    result = []
    for (asin, sku, site), members in sorted(buckets.items()):
        categories = collections.Counter(r['category'] for r in members)
        currencies = sorted({r['currency'] for r in members})
        launches = sorted({r['launch'] for r in members if r['launch'] is not None})
        currency = currencies[0] if len(currencies) == 1 and currencies[0] else None
        sales = [sum_sales([r['sales'][i] for r in members]) for i in range(len(MONTHS))]
        inventory = [sum_sales([r['inventory'][i] for r in members]) for i in range(len(MONTHS))]
        amounts = []
        for i in range(len(MONTHS)):
            vals = [r['amounts'][i] for r in members]
            amounts.append(sum(vals) if currency and all(v is not None for v in vals) else None)
        result.append(dict(asin=asin, sku=sku, site=site,
            category=categories.most_common(1)[0][0], currency=currency,
            launch=launches[0] if launches else None, sales=sales, amounts=amounts, inventory=inventory,
            source_rows=[r['source_row'] for r in members], categories=dict(categories),
            currencies=currencies, launches=launches,
            missing_sales=[sum(r['sales'][i] is None for r in members) for i in range(len(MONTHS))],
            missing_inventory=[sum(r['inventory'][i] is None for r in members) for i in range(len(MONTHS))]))
    return result


def make_sample(product, current_index, horizon):
    assert 0 <= current_index < len(MONTHS) and 1 <= horizon <= 6
    ordinal = 2024 * 12 + current_index
    launch = product['launch']
    age = None if launch is None else ordinal - (launch.year * 12 + launch.month - 1)
    if age is not None and age < 0:
        return None
    target_index = current_index + horizon
    lags = [product['sales'][current_index - j] if current_index >= j else None for j in range(6)]
    avg3 = sum(lags[:3]) / 3 if all(v is not None for v in lags[:3]) else None
    avg6 = sum(lags) / 6 if all(v is not None for v in lags) else None
    amount = product['amounts'][current_index]
    price = amount / lags[0] if (product['currency'] and lags[0] is not None and lags[0] > 0
                                and amount is not None and amount >= 0) else None
    row = [product['asin'], product['sku'], product['category'], product['site'],
           MONTHS[current_index], (ordinal + horizon) % 12 + 1, horizon, age,
           *lags, avg3, avg6, product['currency'], price, product['inventory'][current_index]]
    label = product['sales'][target_index] if target_index < len(MONTHS) else None
    return row, label


def column_map(top, bottom):
    found = {'sales': {}, 'amounts': {}, 'inventory': {}}
    year, kind = None, None
    for i, (a, b) in enumerate(zip(top, bottom)):
        if a is not None:
            match = re.fullmatch(r'(20\d{2})年(销售数量|订单销售额（本位币）)', clean(a))
            year, kind = (int(match[1]), 'sales' if match[2] == '销售数量' else 'amounts') if match else (None, None)
            stock = re.fullmatch(r'(20\d{2})年?库存', clean(a))
            if stock:
                year, kind = int(stock[1]), 'inventory'
        if kind and year in (2024, 2025, 2026):
            match = re.fullmatch(r'(\d{1,2})月', clean(b))
            if kind == 'inventory':
                stock_month = re.fullmatch(r'(?:库存[（(])?(\d{2})\.(\d{1,2})月[）)]?', clean(b))
                if stock_month and 2000 + int(stock_month[1]) == year:
                    match = re.fullmatch(r'(\d{1,2})月', stock_month[2] + '月')
            if match:
                ym = f'{year}-{int(match[1]):02}'
                if ym in MONTHS:
                    if ym in found[kind]:
                        raise ValueError(f'Duplicate source column: {kind} {ym}')
                    found[kind][ym] = i
    for kind in found:
        if set(found[kind]) != set(MONTHS):
            raise ValueError(f'Incomplete source headers: {kind} {found[kind]}')
    return found


def read_source(source):
    wb = openpyxl.load_workbook(source, read_only=True, data_only=True)
    sheet = next(s for s in wb if s.title.strip() == '2021-2026年')
    it = sheet.iter_rows(values_only=True)
    top, bottom = next(it), next(it)
    columns = column_map(top, bottom)
    # Guard metadata columns against an upstream workbook layout change.
    for i, expected in {4: '产品类目', 9: '店铺', 10: '币种', 11: 'asin', 12: '产品编号'}.items():
        assert clean(top[i]) == expected, (i, top[i], expected)
    assert clean(bottom[2]) == '上架时间-开发' or clean(top[2]) == '上架时间-开发'
    records, rejected, issues = [], [], []
    counts = collections.Counter()
    country_counts = collections.Counter()
    for line, row in enumerate(it, 3):
        counts['worksheet_data_rows'] += 1
        if line % 3000 == 0:
            print(f'Read {line} source rows', flush=True)
        if not any(v is not None for v in row[:17]):
            counts['blank_metadata_rows'] += 1
            continue
        counts['nonblank_source_rows'] += 1
        asin, sku, category, currency = clean(row[11]).upper(), clean(row[12]), clean(row[4]), clean(row[10]).upper()
        site, method = resolve_site(row[9], currency)
        reasons = []
        if not asin: reasons.append('asin缺失')
        if not sku: reasons.append('产品编号缺失')
        if not category: reasons.append('产品类目缺失')
        if site is None: reasons.append('站点无法解析且币种不支持')
        # Exclude repeated headers, totals, malformed identifiers; record every excluded row.
        if asin and not re.fullmatch(r'[A-Z0-9]{10}', asin): reasons.append('非有效ASIN/非商品行')
        if reasons:
            rejected.append([line, asin, sku, category, clean(row[9]), currency, '；'.join(reasons)])
            for reason in reasons: counts['skip_' + reason] += 1
            continue
        counts['accepted_source_rows'] += 1
        counts['site_' + method] += 1
        country_counts[site] += 1
        launch = parse_launch(row[2])
        if clean(row[2]) and launch is None:
            issues.append([line, 'C', '上架时间无法解析', clean(row[2])])
        if launch is None: counts['source_launch_missing'] += 1
        r = dict(asin=asin, sku=sku, category=category, site=site, currency=currency,
                 launch=launch, source_row=line, shop=clean(row[9]), site_method=method)
        for kind in ('sales', 'amounts', 'inventory'):
            values = []
            for ym in MONTHS:
                index = columns[kind][ym]
                value = row[index]
                if value is None or clean(value) == '':
                    value = None
                    counts['source_missing_' + kind] += 1
                elif not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value):
                    issues.append([line, get_column_letter(index + 1), kind + '非数值', clean(value)])
                    value = None
                elif kind == 'sales' and (value < 0 or int(value) != value):
                    issues.append([line, get_column_letter(index + 1), '销量负数或非整数（保留原值）', value])
                elif kind == 'inventory' and (value < 0 or int(value) != value):
                    issues.append([line, get_column_letter(index + 1), '库存负数或非整数（保留原值）', value])
                values.append(value)
            r[kind] = values
        records.append(r)
    wb.close()
    audit = dict(counts=counts, source_rows_by_site=country_counts,
                 source_sheet=sheet.title,
                 columns={kind: {ym: get_column_letter(i + 1) for ym, i in mapping.items()}
                          for kind, mapping in columns.items()})
    return records, rejected, issues, audit


def write_csv(path, headers, rows):
    with path.open('w', newline='', encoding='utf-8-sig') as f:
        writer = csv.writer(f)
        writer.writerow(headers)
        writer.writerows(rows)


def generate(source, output):
    output.mkdir(parents=True, exist_ok=True)
    records, rejected, issues, audit = read_source(source)
    products = aggregate(records)
    audit['source'] = str(source.resolve())
    audit['source_sha256'] = hashlib.file_digest(source.open('rb'), 'sha256').hexdigest()
    audit['generated_at'] = dt.datetime.now().isoformat(timespec='seconds')
    audit['product_groups'] = len(products)
    audit['groups_by_site'] = dict(collections.Counter(p['site'] for p in products))
    audit['multi_source_groups'] = sum(len(p['source_rows']) > 1 for p in products)
    audit['category_conflict_groups'] = sum(len(p['categories']) > 1 for p in products)
    audit['currency_conflict_groups'] = sum(len(p['currencies']) > 1 for p in products)
    audit['launch_conflict_groups'] = sum(len(p['launches']) > 1 for p in products)
    audit['groups_missing_launch'] = sum(p['launch'] is None for p in products)
    audit['all_missing_sales_group_months'] = sum(v is None for p in products for v in p['sales'])
    audit['partial_missing_sales_group_months'] = sum(0 < n < len(p['source_rows']) for p in products for n in p['missing_sales'])
    audit['zero_sales_group_months'] = sum(v == 0 for p in products for v in p['sales'])
    audit['inventory_definition'] = '当前年月的月末库存（用户已确认）'
    audit['all_missing_inventory_group_months'] = sum(v is None for p in products for v in p['inventory'])
    audit['partial_missing_inventory_group_months'] = sum(0 < n < len(p['source_rows']) for p in products for n in p['missing_inventory'])
    audit['zero_inventory_group_months'] = sum(v == 0 for p in products for v in p['inventory'])
    # Serialize accepted source values for independent, reproducible reconciliation.
    (output / 'accepted_source_rows.json').write_text(json.dumps(records, ensure_ascii=False, default=str), encoding='utf-8')
    write_csv(output / 'skipped_source_rows.csv', ['源表行号', 'asin', '自定义sku', '类目', '店铺', '币种', '跳过原因'], rejected)
    write_csv(output / 'source_issues.csv', ['源表行号', '源列', '问题', '原值'], issues)
    write_csv(output / 'source_mapping.csv', ['asin', '自定义sku', '站点', '源表行号', '店铺', '原类目', '原币种', '上架日期', '站点解析方式'],
              ([r['asin'], r['sku'], r['site'], r['source_row'], r['shop'], r['category'], r['currency'], r['launch'], r['site_method']] for r in records))
    write_csv(output / 'group_conflicts.csv', ['asin', '自定义sku', '站点', '类目计数', '币种集合', '有效上架日期集合', '采用类目', '采用币种', '采用上架日期'],
              ([p['asin'], p['sku'], p['site'], json.dumps(p['categories'], ensure_ascii=False), '|'.join(p['currencies']),
                '|'.join(map(str, p['launches'])), p['category'], p['currency'], p['launch']]
               for p in products if len(p['categories']) > 1 or len(p['currencies']) > 1 or len(p['launches']) > 1))
    write_csv(output / 'monthly_merged.csv', ['asin', '自定义sku', '类目', '站点', '年月', '销量', '币种', '销售额', '上架日期', '来源行数', '销量缺失来源行数', '月末库存', '库存缺失来源行数'],
              ([p['asin'], p['sku'], p['category'], p['site'], ym, p['sales'][i], p['currency'], p['amounts'][i],
                p['launch'], len(p['source_rows']), p['missing_sales'][i], p['inventory'][i], p['missing_inventory'][i]] for p in products for i, ym in enumerate(MONTHS)))
    features_path, train_path = output / 'features.csv', output / 'training.csv'
    feature_counts, train_counts = collections.Counter(), collections.Counter()
    feature_missing, train_missing = collections.Counter(), collections.Counter()
    distributions = {k: collections.Counter() for k in ['features_current_month', 'training_current_month', 'training_horizon', 'training_site']}
    with features_path.open('w', newline='', encoding='utf-8-sig') as ff, train_path.open('w', newline='', encoding='utf-8-sig') as tf:
        fw, tw = csv.writer(ff), csv.writer(tf)
        fw.writerow(HEADERS)
        tw.writerow(HEADERS + ['目标月销量'])
        for p in products:
            for i in range(len(MONTHS)):
                for h in range(1, 7):
                    sample = make_sample(p, i, h)
                    if sample is None:
                        feature_counts['before_launch_excluded'] += 1
                        continue
                    row, label = sample
                    fw.writerow(row)
                    feature_counts['rows'] += 1
                    distributions['features_current_month'][row[4]] += 1
                    for col, val in zip(HEADERS, row):
                        if val is None: feature_missing[col] += 1
                    if label is not None:
                        tw.writerow(row + [label])
                        train_counts['rows'] += 1
                        distributions['training_current_month'][row[4]] += 1
                        distributions['training_horizon'][h] += 1
                        distributions['training_site'][p['site']] += 1
                        if label == 0: train_counts['zero_label_rows'] += 1
                        for col, val in zip(HEADERS, row):
                            if val is None: train_missing[col] += 1
                    else:
                        reason = 'target_out_of_range' if i + h >= len(MONTHS) else 'target_sales_missing'
                        train_counts[reason] += 1
    audit.update(features=feature_counts, training=train_counts,
                 feature_missing=dict(feature_missing), training_missing=dict(train_missing),
                 distributions=distributions, rejected_rows=len(rejected), source_issue_count=len(issues))
    reconciliation = []
    for site in ('DE', 'UK', 'US'):
        for i, ym in enumerate(MONTHS):
            raw = sum(r['sales'][i] or 0 for r in records if r['site'] == site)
            merged = sum(p['sales'][i] or 0 for p in products if p['site'] == site)
            assert math.isclose(raw, merged, abs_tol=1e-8), (site, ym, raw, merged)
            reconciliation.append([site, ym, raw, merged, merged - raw])
    write_csv(output / 'sales_reconciliation.csv', ['站点', '年月', '有效源行销量合计', '合并后销量合计', '差额'], reconciliation)
    inventory_reconciliation = []
    for site in ('DE', 'UK', 'US'):
        for i, ym in enumerate(MONTHS):
            raw = sum(r['inventory'][i] or 0 for r in records if r['site'] == site)
            merged = sum(p['inventory'][i] or 0 for p in products if p['site'] == site)
            assert math.isclose(raw, merged, abs_tol=1e-8), (site, ym, raw, merged)
            inventory_reconciliation.append([site, ym, raw, merged, merged - raw])
    write_csv(output / 'inventory_reconciliation.csv', ['站点', '年月', '有效源行月末库存合计', '合并后月末库存合计', '差额'], inventory_reconciliation)
    (output / 'quality_report.json').write_text(json.dumps(audit, ensure_ascii=False, indent=2), encoding='utf-8')
    report = f'''# 销量训练数据集

来源：{source.name} / {audit['source_sheet']}。当前年月覆盖 2024-01 至 2026-08。

- 有效源行：{len(records):,}；跳过：{len(rejected):,}；空白元数据行：{audit['counts']['blank_metadata_rows']:,}。
- 合并商品（asin＋sku＋站点）：{len(products):,}；包含多条源行的商品：{audit['multi_source_groups']:,}。
- 完整特征集 features.csv：{feature_counts['rows']:,} 行，19 列。
- 有标签训练集 training.csv：{train_counts['rows']:,} 行，20 列。
- 当前月库存缺失：训练集 {train_missing['当前月库存']:,} 行（{train_missing['当前月库存'] / train_counts['rows']:.1%}），完整特征集 {feature_missing['当前月库存']:,} 行。
- 零销量训练标签：{train_counts['zero_label_rows']:,} 行（{train_counts['zero_label_rows'] / train_counts['rows']:.1%}）；当前价格缺失：{train_missing['当前价格']:,} 行（{train_missing['当前价格'] / train_counts['rows']:.1%}）。
- 因目标超出 2026-08 未进入训练集：{train_counts['target_out_of_range']:,} 行；目标销量为空：{train_counts['target_sales_missing']:,} 行。
- 上架前起点排除：{feature_counts['before_launch_excluded']:,} 行。
- 全部源行销量为空的商品月份：{audit['all_missing_sales_group_months']:,}；部分源行为空但保留有效销量的商品月份：{audit['partial_missing_sales_group_months']:,}。
- 类目冲突：{audit['category_conflict_groups']:,} 组；币种冲突：{audit['currency_conflict_groups']:,} 组；上架日期冲突：{audit['launch_conflict_groups']:,} 组。
- 无有效上架日期：{audit['groups_missing_launch']:,} 组，产品年龄为空。
- 源数据问题记录：{len(issues):,} 条，见 source_issues.csv。

## 使用口径

按 asin＋产品编号＋映射后站点合并。部分成员缺失按 0 求和，全部为空则为空；真实 0 保留。每个起点预测未来 1～6 月。目标月仅为月份数字，目标年份由当前年月＋预测距离确定。

历史窗口不使用 2024 年以前数据；近三月/近六月均值分别要求 3/6 个月均非空。产品年龄采用组内最早有效上架日期，月差计算；不以开发日期替代。类目采用源行众数，平局取最早源行。

当前价格是当月本位币销售额之和÷销量之和，为成交均价代理，并非挂牌售价。金额任一成员缺失、币种不一致或缺失、销量为空或非正数时价格为空；不向前或向后填充价格。

当前月库存为当前年月的月末库存（用户已确认），来源为 2024 年 VJ:VU、2025 年 VV:WG、2026 年 1—8 月 WH:WO。同一当前年月的六个预测距离共用该库存；不使用未来目标月份库存。按商品键求和，部分缺失按 0、全部缺失留空。库存缺失不删除样本，库存 0 不等同于整月断货。

站点优先使用冒号后的两位国家代码，US/UK 保留，其余映射 DE；无法提取时仅支持 EUR/GBP/USD 补判为 DE/UK/US。无法解析的日期留空并记录；非商品行及不符合 10 位字母数字 ASIN 结构的行列入跳过明细。

源表是一个历史汇总快照，类目和上架时间没有逐月版本。数据反映实际销量，不代表消除断货影响后的潜在需求。标签列“目标月销量”不得作为模型输入。训练/验证应按时间切分，并保证训练标签不越过验证起点。

## 文件与追溯

- training.csv：可用于监督训练，19 个特征（最后一个为当前月库存）＋目标月销量。
- features.csv：全部有效起点与六个预测距离，含尚无标签的目标。
- monthly_merged.csv：32 个月的商品合并销量、金额、月末库存与缺失来源计数。
- source_mapping.csv：商品键对应原始 Excel 行号、店铺及解析依据。
- skipped_source_rows.csv / source_issues.csv / group_conflicts.csv：跳过与冲突明细。
- sales_reconciliation.csv：3 个站点×32 个月销量对账，全部差额为 0。
- inventory_reconciliation.csv：3 个站点×32 个月月末库存对账；原表含小数库存，允许浮点求和误差，逐项以 0.00000001 为绝对差额容差。
- quality_report.json：分布、缺失数、源列映射及源文件 SHA-256。
- accepted_source_rows.json：有效源行的提取值，供独立复核；日期为 ISO 字符串。

CSV 使用 UTF-8 BOM，空单元格表示缺失值。标识列应按字符串读取。复现命令：`python build_training_dataset.py`。
生成后运行 `python verify_training_dataset.py` 复核所有样本、库存及标签，结果写入 verification.json。
'''
    report = report.replace('2026-08', MONTHS[-1]).replace('32 个月', f'{len(MONTHS)} 个月').replace('32 个月', f'{len(MONTHS)} 个月')
    report = report.replace('2026 年 1—8 月 WH:WO', '2026 年库存列详见 quality_report.json 中的 columns.inventory')
    (output / 'README.md').write_text(report, encoding='utf-8')
    print(json.dumps({k: audit[k] for k in ['product_groups', 'features', 'training', 'rejected_rows', 'source_issue_count']}, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=ROOT / 'data/每月数据对比表-美国+欧洲21.9-26.8.xlsx')
    parser.add_argument('--output', type=Path, default=ROOT / 'outputs/sales_training_202401_202608')
    parser.add_argument('--end-month', default='2026-08', choices=['2026-08', '2026-09'])
    args = parser.parse_args()
    if args.end_month == '2026-09':
        MONTHS = MONTHS + ['2026-09']
    generate(args.source, args.output)
