from pathlib import Path
import numpy as np
import pandas as pd
from .evaluate import score
from .region_rules import CONTINENTAL_EU


def previous_comparison(previous,current):
    p=previous.copy()
    bad=p.sku.isna()|p.sku.isin(['','-']);p=p.loc[~bad].copy()
    unknown=set(p.site.unique())-CONTINENTAL_EU-{'US','UK'}
    if unknown:raise ValueError('unknown previous region')
    p['site']=p.site.where(p.site.isin(['US','UK']),'DE')
    keys=['asin','sku','site','origin','target','horizon']
    cols=['y_units','direct_selected','split_pure','baseline_split']
    grouped=p.groupby(keys,dropna=False)[cols].sum(min_count=1)
    grouped['members']=p.groupby(keys,dropna=False).size()
    grouped['known']=p.groupby(keys,dropna=False).y_units.count()
    grouped=grouped.reset_index().rename(columns={'y_units':'previous_units'})
    newcols=['selected_fixed','direct','learned_both_raw','learned_both']
    c=current[keys+['y_units']+newcols].rename(columns={'y_units':'current_units'})
    joined=c.merge(grouped,on=keys,how='inner',validate='one_to_one')
    valid=joined.known.eq(joined.members)&joined.current_units.notna()&np.isclose(joined.current_units,joined.previous_units,rtol=0,atol=1e-8)
    matched=joined.loc[valid].copy();metrics=[];coverage=[]
    for h,g in joined.groupby('horizon'):
        same=matched[matched.horizon.eq(h)]
        coverage.append({'horizon':int(h),'matched_keys':len(g),'comparable_keys':len(same),
            'excluded_incomplete_or_different_actual_keys':len(g)-len(same),
            'comparable_actual_units':float(same.current_units.sum())})
        if same.empty:continue
        for method,col in [('previous_aggregated_direct','direct_selected'),('previous_aggregated_split','split_pure'),
            ('previous_aggregated_fixed','baseline_split'),('new_fixed','selected_fixed'),('new_direct','direct'),
            ('new_learned_raw','learned_both_raw'),('new_learned','learned_both')]:
            metrics.append({'horizon':int(h),'method':method,**score(same.current_units,same[col])})
        rows=p.merge(same[keys],on=keys,how='inner',validate='many_to_one')
        np.testing.assert_allclose(rows.y_units.sum(),same.current_units.sum())
        for method,col in [('previous_store_direct','direct_selected'),('previous_store_split','split_pure')]:
            metrics.append({'horizon':int(h),'method':method,**score(rows.y_units,rows[col])})
    return pd.DataFrame(metrics),pd.DataFrame(coverage)


def write_eu_report(out,metrics,selection,quality,coverage,comparison):
    lines=['# 欧洲大陆合并 DE 与固定流量规则实验','',
        'DE/FR/ES/IT/NL 合并为 DE，US/UK 保留。训练和评分粒度为 ASIN＋SKU＋合并站点。原始数据和此前实验保留。',
        '此轮复用已查看过的历史测试期，不是新的盲测。规则选择只用2025-09—12原点的验证结果；测试仍是2026-04—09原点、截至10月已有标签的h=1/2/3（6/5/4折）。','',
        '## 同粒度销量结果','',
        '| 距离 | 方法 | WAPE | Bias | 已知实际记录 |','|---|---|---:|---:|---:|']
    show=['sales_last','learned_both_raw','learned_both','direct_raw','direct','selected_fixed_cvr','selected_model_cvr','selected_fixed']
    for h,g in metrics.groupby('horizon'):
        v=g.set_index('method')
        for method in show:
            r=v.loc[method]
            lines.append(f'| {int(h)} | {method} | {r.wape:.2%} | {r.bias:.2%} | {int(r.n):,} |')
    lines+=['','方法：`learned_both_raw`为合并后重新训练的两分量、未路由；`learned_both`应用同样缺失/零流量路由；`direct_raw/direct`为同样核心特征的直接销量模型路由前/后。',
        '`selected_fixed_cvr`固定流量＋平滑转化率，`selected_model_cvr`固定流量＋训练转化率；各自规则及整体组合均按验证选择，不能按测试反选。','',
        '## 冻结的规则','']
    names={'last':'上月日均','weighted3':'近三月加权日均','median3':'近三月日均中位数','seasonal':'上月日均乘限幅同比季节系数'}
    for h,s in selection.items():
        rule,kind=s['selected'].split('__')
        lines.append(f'- h={h}：{names[rule]}，转化率方式为 {kind}；固定转化率组最佳 {s["fixed_cvr"]}，模型转化率组最佳 {s["model_cvr"]}。')
    lines+=['','固定规则定义：','',
        '- 上月日均：原点Sessions/原点天数×目标月天数。',
        '- 加权：近三月日均Sessions，旧到新权重1、2、3；缺月不挪动日历，有效权重重新归一化。',
        '- 中位数：近三月有效日均Sessions中位数×目标月天数。',
        '- 季节规则：上月日均×sqrt(clip(去年目标月日均/去年原点月日均,0.5,2))×目标月天数；同比缺失/零分母时倍率1。',
        '- 转化率规则：近三月加权有效件数/Sessions，并用300伪Sessions的截至原点站点先验平滑。训练转化率沿用Poisson exposure模型，只用原点之前已到达标签。','',
        '## 缺失与路由','',
        f'- 原月度有效记录 {quality["input_rows"]:,}，聚合后 {quality["aggregated_rows"]:,}；SKU不可识别排除{quality["excluded_sku_rows"]}行、{quality["excluded_sku_units"]:,.0f}件。',
        f'- 合并后有 {quality["partial_flow_rows"]:,} 行部分成员Sessions缺失。合并Sessions只有成员全部已知且无零流量正销量冲突时才有效；否则保留NaN，不拿部分流量除全部销量。',
        '- `sales_fallback`：原点流量缺失/异常，回退上月日均销量。分量显示中的Sessions=兜底销量/稳定转化率，是合成值，不能当成观测流量。',
        '- `zero_hold`：原点零流量且零销量，维持零；有重启投放计划时应由运营覆盖。原点其余情况为normal。',
        '- 流量规则、模型分量和直接销量路由版均应用相同原点规则，另外保留未路由模型，避免把路由收益误归于规则或合并。',
        '- 缺失目标销量不视为零；预测池在原点确定。按正常正流量原点、缺失/零路由分别评分。','',
        '## 与上一轮的粒度对照','',
        'previous_comparison_metrics.csv 在旧、新实际逐商品一致且上一轮成员标签完整的相同组合上，给出上一轮店铺层、上一轮预测重聚合、新训练模型和新规则结果。',
        '上一轮店铺层与重聚合层仅差绝对误差计算前是否求和，可用于观察抵消效应；新方法和旧方法主表不是同一个原始商品池，不能直接把两个总体WAPE之差解释为改进。']
    if not comparison.empty:
        lines+=['','| 距离 | 同一标签子集方法 | WAPE | Bias |','|---|---|---:|---:|']
        for _,r in comparison.iterrows():lines.append(f'| {int(r.horizon)} | {r.method} | {r.wape:.2%} | {r.bias:.2%} |')
    lines+=['','## 输出与复现','',
        '- `forecast_h123.csv`：原点2026-10，对2026-11/12与2027-01预测；包含预测Sessions、转化率、件数和route_status。',
        '- `test_metrics.csv`、`test_monthly.csv`、`test_by_site.csv`、`test_by_route.csv`：总体、逐月、区域及路由WAPE/Bias。',
        '- `flow_metrics.csv`：真实目标流量已知且原点正常流量子集的流量评分，避免把合成兜底Sessions当作正常流量规则表现。',
        '- `coverage.csv`、`previous_comparison_coverage.csv`：覆盖范围；`training_audit.json`：训练截止；`verification.json`：独立复算。',
        '- `datasets/`：聚合月度表、特征及h1/2/3样本的Parquet与CSV；`models/`：最终9个核心模型。',
        '- 运行：`python -m forecast.eu_experiment`。没有库存、真实未来广告计划；未将本次测试用于重新调参。']
    (Path(out)/'report.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
