"""Run the existing 1-3 month ensemble recursively in four three-month blocks."""
import argparse
import json
from pathlib import Path
import numpy as np
import pandas as pd
from historical_features import augment_asof, KEY
from tree_ensemble import predict_tree_ensemble

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--model-dir', default='outputs/lightgbm_xgboost_ensemble_1_3_20260928_v2')
    parser.add_argument('--features', default='outputs/sales_training_202401_202608/features.csv')
    parser.add_argument('--monthly', default='outputs/sales_training_202401_202608/monthly_merged.csv')
    parser.add_argument('--output', default='outputs/recursive_forecast_12m_20261103')
    parser.add_argument('--months', type=int, default=12)
    args = parser.parse_args()
    if args.months < 3 or args.months % 3:
        parser.error('months must be a positive multiple of 3')
    out = Path(args.output)
    if out.exists():
        raise ValueError('Output exists; choose a new version')
    model = Path(args.model_dir)
    source = args.features
    dtype = {'asin':str,'自定义sku':str,'站点':str}
    features = pd.read_csv(source, dtype=dtype)
    start = pd.Period(features['当前年月'].max(),freq='M')
    base = features.loc[(features['当前年月']==str(start)) & features['预测距离'].eq(1)].copy()
    if base.duplicated(KEY).any():
        raise ValueError('Duplicate latest product rows')
    monthly = pd.read_csv(args.monthly,dtype=dtype)
    monthly = monthly.loc[pd.PeriodIndex(monthly['年月'],freq='M')<=start, KEY+['年月','销量','月末库存']].copy()
    lags = ['近一月销量','前两月销量','前三月销量','前四月销量','前五月销量','前六月销量']
    results, inputs = [], []
    for block in range(args.months // 3):
        origin = start + block*3
        template = base.copy()
        template['当前年月'] = str(origin)
        template['产品年龄'] = pd.to_numeric(base['产品年龄'],errors='raise') + block*3
        for j,name in enumerate(lags):
            history = monthly.loc[monthly['年月'].eq(str(origin-j)),KEY+['销量']].rename(columns={'销量':name})
            template = template.drop(columns=name).merge(history,on=KEY,how='left',validate='one_to_one',sort=False)
        template['近三月平均销量'] = template[lags[:3]].mean(axis=1).where(template[lags[:3]].notna().all(axis=1))
        template['近六月平均销量'] = template[lags].mean(axis=1).where(template[lags].notna().all(axis=1))
        batch = []
        for horizon in (1,2,3):
            part = template.copy()
            part['预测距离'] = horizon
            part['目标月'] = (origin+horizon).month
            part['目标年月'] = str(origin+horizon)
            part['距初始起点月数'] = block*3+horizon
            batch.append(part)
        batch = augment_asof(pd.concat(batch,ignore_index=True),monthly)
        components = predict_tree_ensemble(batch,model,return_components=True)
        batch['预测月销量'] = components['prediction']
        batch['XGBoost权重'] = components['xgboost_weight']
        batch['高销量门控概率'] = components['gate_probability']
        batch['递推轮次'] = block+1
        inputs.append(batch)
        results.append(batch[KEY+['类目','币种','当前年月','目标年月','预测距离',
            '距初始起点月数','递推轮次','预测月销量','XGBoost权重','高销量门控概率']])
        additions = batch[KEY+['目标年月','预测月销量','当前月库存']].rename(columns={
            '目标年月':'年月','预测月销量':'销量','当前月库存':'月末库存'})
        monthly = pd.concat([monthly,additions],ignore_index=True)
        print(f'block={block+1} origin={origin} rows={len(batch)} total={batch["预测月销量"].sum():.2f}',flush=True)
    predictions = pd.concat(results,ignore_index=True)
    assert len(predictions)==len(base)*args.months
    assert not predictions.duplicated(KEY+['目标年月']).any()
    assert np.isfinite(predictions['预测月销量']).all() and predictions['预测月销量'].ge(0).all()
    out.mkdir(parents=True)
    predictions.to_csv(out/'predictions.csv',index=False,encoding='utf-8-sig')
    pd.concat(inputs,ignore_index=True).to_csv(out/'recursive_inputs.csv',index=False,encoding='utf-8-sig')
    wide = predictions.pivot(index=KEY,columns='目标年月',values='预测月销量')
    wide[f'未来{args.months}月合计'] = wide.sum(axis=1)
    wide.reset_index().to_csv(out/f'product_{args.months}m_summary.csv',index=False,encoding='utf-8-sig')
    for year in sorted({str(value)[:4] for value in predictions['目标年月']}):
        year_rows = predictions.loc[predictions['目标年月'].str.startswith(year+'-')]
        if year_rows['目标年月'].nunique() == 12:
            annual = year_rows.pivot(index=KEY,columns='目标年月',values='预测月销量')
            annual[f'{year}年预计销量'] = annual.sum(axis=1)
            annual.reset_index().to_csv(out/f'product_{year}_summary.csv',index=False,encoding='utf-8-sig')
    summary = predictions.groupby('目标年月',as_index=False)['预测月销量'].sum()
    summary.to_csv(out/'monthly_summary.csv',index=False,encoding='utf-8-sig')
    manifest = {'model':str(model),'features_source':source,'monthly_source':args.monthly,'actual_through':str(start),
        'forecast_from':str(start+1),'forecast_through':str(start+args.months),
        'products':len(base),'prediction_rows':len(predictions),
        'assumptions':['price and month-end inventory fixed at latest origin',
            f'{args.months // 3} blocks of direct horizons 1-3; predictions become history after each block',
            'no replenishment plan or inventory depletion simulation',
            'latest feature snapshot universe includes products with zero/missing recent sales'],
        'verified_unique_product_month':True,'verified_finite_nonnegative':True}
    (out/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
    print(summary.to_string(index=False),flush=True)

if __name__=='__main__':
    main()
