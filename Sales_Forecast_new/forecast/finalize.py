"""Independent artifact checks, corrected diagnostics and origin-stability slices."""
from pathlib import Path
import argparse
import hashlib
import json
import numpy as np
import pandas as pd
from .evaluate import component_diagnostics,metrics_table,stability_groups

METHODS=['baseline_last','baseline_seasonal','baseline_split','split_pure','split_selected','direct_selected','selected_overall']


def finalize(out,datasets):
    out=Path(out);datasets=Path(datasets)
    test=pd.read_parquet(out/'test_predictions.parquet')
    final=pd.read_parquet(out/'forecast_h123.parquet')
    features=pd.read_parquet(datasets/'origin_features.parquet')
    audits=json.loads((out/'training_audit.json').read_text(encoding='utf-8'))
    metadata=json.loads((out/'run_manifest.json').read_text(encoding='utf-8'))
    recorded=pd.read_csv(out/'test_metrics.csv')
    checks={}
    checks['training_cutoff']=all(pd.Timestamp(a['max_training_target'])<=pd.Timestamp(a['origin']) for a in audits)
    checks['forecast_targets']=sorted(final.target.dt.strftime('%Y-%m').unique())==['2026-11','2026-12','2027-01']
    checks['forecast_unique']=not final.duplicated(['shop','asin','origin','horizon']).any()
    checks['component_product']=bool(np.allclose(final.predicted_sessions*final.predicted_unit_cvr,final.forecast_units))
    checks['no_actuals_in_final']=bool(final.y_units.isna().all() and final.y_sessions.isna().all())
    checks['test_origin_counts']={str(int(h)):int(g.origin.nunique()) for h,g in test.groupby('horizon')}
    assert checks['test_origin_counts']=={'1':6,'2':5,'3':4}
    for _,r in recorded.iterrows():
        g=test[(test.horizon==r.horizon)&test.y_units.notna()]
        actual=g.y_units.to_numpy();pred=g[r.method].to_numpy()
        assert np.isfinite(pred).all()
        np.testing.assert_allclose(np.abs(pred-actual).sum()/actual.sum(),r.wape,rtol=1e-12)
        np.testing.assert_allclose((pred-actual).sum()/actual.sum(),r.bias,rtol=1e-12,atol=1e-12)
        assert len(g)==r.n
    checks['independently_recomputed_sales_metrics']=True
    assert all(v for v in checks.values())
    diagnostics={str(int(h)):{'pure':component_diagnostics(g,'pure_sessions','pure_cvr'),
        'selected':component_diagnostics(g,'selected_sessions','selected_cvr')} for h,g in test.groupby('horizon')}
    (out/'component_diagnostics.json').write_text(json.dumps(diagnostics,indent=2,allow_nan=False),encoding='utf-8')
    needed=[f'{p}_{s}3' for p in ['sessions_daily','unit_cvr'] for s in ['mean','std','count']]
    extra=[c for c in needed if c not in test]
    joined=test.merge(features[['shop','asin','origin']+extra],on=['shop','asin','origin'],how='left',validate='many_to_one')
    groups=stability_groups(joined)
    for c in groups:joined[c]=groups[c]
    slices=[]
    for col in groups:
        table=metrics_table(joined,METHODS,['horizon',col]).rename(columns={col:'group_value'})
        table['group_type']=col;slices.append(table)
    stable=pd.concat(slices,ignore_index=True)
    stable.to_csv(out/'test_stability.csv',index=False,encoding='utf-8-sig')
    (out/'verification.json').write_text(json.dumps(checks,ensure_ascii=False,indent=2),encoding='utf-8')
    lines=['# 实验结论与完整性核对','',
        '以下结论来自固定规则的逐原点测试，未据测试成绩改选模型。h=1/2/3分别覆盖6/5/4个原点。','',
        '| 距离 | 上月销量基线 | 固定流量×转化率 | 两项均用模型 | 验证选择的分量方案 | 直接销量模型 |','|---|---:|---:|---:|---:|---:|']
    for h,g in recorded.groupby('horizon'):
        values=g.set_index('method')
        cols=['baseline_last','baseline_split','split_pure','split_selected','direct_selected']
        lines.append('| h='+str(int(h))+' | '+' | '.join(f'{values.loc[c,"wape"]:.2%}' for c in cols)+' |')
    lines+=['','分量方案是否优于直接销量模型：','']
    for h,g in recorded.groupby('horizon'):
        v=g.set_index('method');diff=(v.loc['direct_selected','wape']-v.loc['split_selected','wape'])*100
        word='降低' if diff>=0 else '增加'
        lines.append(f'- h={int(h)}：WAPE 相比分直接销量模型{word} {abs(diff):.2f} 个百分点；分量方案 Bias={v.loc["split_selected","bias"]:.2%}，直接模型 Bias={v.loc["direct_selected","bias"]:.2%}。')
    lines+=['','## 分量误差诊断','',
        'Sessions 自身评分包含全部已知流量（包括0）；oracle仅限流量>0且转化标签有效的同一子集，不能部署。','',
        '| 距离 | 分量方案流量WAPE | 转化率加权MAE | 使用真实转化率后的销量WAPE | 使用真实流量后的销量WAPE |','|---|---:|---:|---:|---:|']
    for h in ['1','2','3']:
        x=diagnostics[h]['selected']
        lines.append(f'| h={h} | {x["sessions"]["wape"]:.2%} | {x["sessions_weighted_cvr_mae"]:.2%} | {x["oracle_actual_cvr"]["wape"]:.2%} | {x["oracle_actual_sessions"]["wape"]:.2%} |')
    lines+=['','## 原点可得的稳定性分组','',
        '按原点近3个自然月变异系数CV=std/mean分组，至少3个有效月；CV≤20%为stable，20%—50%为moderate，>50%为volatile；不足或不可计算为insufficient。',
        '分组不使用目标实际，不改变验证冻结的模型。各组量级、生命周期和库存情况不同，组间差异只作诊断，不能当成稳定性导致准确率变化的因果证明。','',
        '| 距离 | 分组依据 | 组 | 分量方案WAPE | 直接模型WAPE | 实际件数 |','|---|---|---|---:|---:|---:|']
    for (h,kind,value),g in stable[stable.method.isin(['split_selected','direct_selected'])].groupby(['horizon','group_type','group_value']):
        v=g.set_index('method')
        if pd.isna(v.loc['split_selected','wape']):continue
        lines.append(f'| {int(h)} | {kind} | {value} | {v.loc["split_selected","wape"]:.2%} | {v.loc["direct_selected","wape"]:.2%} | {v.loc["split_selected","actual_units"]:,.0f} |')
    lines+=['','## 检查与边界','',
        '- 已独立复算所有总体销量WAPE/Bias；所有模型同一已知标签样本评分；未知标签不记零。',
        '- 全部训练审计的标签截止不晚于原点；最终三个目标月均无实际标签；分量乘积、原点和主键检查通过。',
        '- 无旧库存模型预测，不能声称超过旧系统。源表无库存，仍不能识别缺货造成的需求截断。',
        '- h1/2/3目标月份范围不同，比较距离差异还应查看test_common_origins.csv；不能把此表当作相同目标月的严格距离消融。',
        '- 已知零流量纳入流量评分；本次补充后处理不改变任何模型预测、验证选择或销量评分。',
        '- 原始训练代码保存在training_source_snapshot；缓存失效和诊断补丁记录在postprocessing_revision.json。',
        '- 详细覆盖见coverage.csv；原点未知新品不在预测池；SKU汇总未做采购组合装换算。']
    (out/'conclusion.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    revision={'training_predictions_changed':False,'selection_changed':False,'sales_scores_changed':False,
        'changes':['flow diagnostics include known zero Sessions','add origin-only stability slices','cleaning cache invalidates with cleaning function signature'],
        'evaluation_code_sha256':hashlib.sha256((Path(__file__).parent/'evaluate.py').read_bytes()).hexdigest()}
    (out/'postprocessing_revision.json').write_text(json.dumps(revision,indent=2),encoding='utf-8')
    print('VERIFIED',json.dumps(checks,ensure_ascii=False),flush=True)
    print(recorded[['horizon','method','wape','bias']].to_string(index=False),flush=True)


def main():
    p=argparse.ArgumentParser();p.add_argument('--output',default='outputs/traffic_cvr_h123_20261116');p.add_argument('--datasets',default='outputs/datasets')
    args=p.parse_args();finalize(args.output,args.datasets)


if __name__=='__main__':main()
