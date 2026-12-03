from pathlib import Path
import json
import pandas as pd

root=Path(__file__).resolve().parents[1]
r=json.loads((root/'analysis/legacy_fixed_flow_comparison.json').read_text(encoding='utf-8'))
lines=['# 旧销量模型与固定流量方案对比','',
    '旧模型为Sales_Forecast项目20261103版本的LightGBM+XGBoost融合历史评估模型；新方案为欧洲大陆合并DE后的固定流量×模型转化率。Bias正数偏高，负数偏低。','',
    '## 相同预测原点、各自原始商品池的参考比较','',
    '原点2026-05，h1/2/3目标2026-06/07/08。预测原点和目标月份一致，但商品池与源实际标签尚未完全一致，不能直接作为严格全量胜负检验。','',
    '| 距离 | 旧WAPE | 旧Bias | 新WAPE | 新Bias | 新WAPE增加百分点 |','|---|---:|---:|---:|---:|---:|']
for row in r['original_pool']:
    o=row['old_ensemble'];n=row['new_fixed_flow']
    lines.append(f"| {row['horizon']} | {o['wape']:.2%} | {o['bias']:.2%} | {n['wape']:.2%} | {n['bias']:.2%} | {(n['wape']-o['wape'])*100:.2f} |")
lines+=['','旧每个距离2728条记录，新分别2152、1940、1849条。旧、新实际销量总量接近不等于逐商品一致。原始逐条预测均未改写、未重训，都是历史复用对照而非新盲测。','',
    '## 同键且同实际的严格子集','',
    '| 距离 | 记录数 | 占新原池销量 | 旧WAPE | 旧Bias | 新WAPE | 新Bias |','|---|---:|---:|---:|---:|---:|---:|']
for row,a in zip(r['equal_actual_pool'],r['alignment']):
    o=row['old_ensemble'];n=row['new_fixed_flow']
    lines.append(f"| {row['horizon']} | {n['n']} | {a['fraction_of_new_original_units']:.2%} | {o['wape']:.2%} | {o['bias']:.2%} | {n['wape']:.2%} | {n['bias']:.2%} |")
lines+=['','该子集只覆盖新方案约10%—12%销量，筛选实际一致会改变商品结构，不能推广其误差到全量。已知实际不同的键分别1017、901、874个，需要先核对源销量口径/映射/修订。','',
    '## 新项目内部同口径完整测试','',
    '同一数据、相同原点、相同SKU+区域粒度、同样缺失与零流量路由，h1/2/3分别6/5/4折。','',
    '| 距离 | 直接销量WAPE | 直接销量Bias | 固定流量WAPE | 固定流量Bias |','|---|---:|---:|---:|---:|']
m=pd.read_csv(root/'outputs/eu_fixed_flow_h123_20261116/test_metrics.csv')
for h,g in m.groupby('horizon'):
    v=g.set_index('method');o=v.loc['direct'];n=v.loc['selected_fixed']
    lines.append(f'| {h} | {o.wape:.2%} | {o.bias:.2%} | {n.wape:.2%} | {n.bias:.2%} |')
lines+=['','结论：本次固定流量方案尚无证据超过旧项目模型；内部同口径对照也未在WAPE上超过直接销量模型。h2/h3总体低估减轻，不代表商品级误差降低。','',
    '详细数字与追溯：legacy_fixed_flow_comparison.json、legacy_fixed_flow_equal_actual.csv；旧源路径见JSON；本轮输出在outputs/eu_fixed_flow_h123_20261116。']
p=root/'analysis/legacy_vs_fixed_flow_comparison.md'
p.write_text('\n'.join(lines)+'\n',encoding='utf-8')
print(p)
print('WAPE gaps (pp)',[round((x['new_fixed_flow']['wape']-x['old_ensemble']['wape'])*100,4) for x in r['original_pool']])
