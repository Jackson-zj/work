"""Prepare September training features and score the frozen August-origin forecast."""
import hashlib
import json
from pathlib import Path
import numpy as np
import pandas as pd
from historical_features import augment_asof, KEY
from sales_model import metrics

ROOT = Path('outputs/september_update_20261103')
RAW = Path('outputs/sales_training_202401_202609')
PREDICTIONS = Path('outputs/recursive_forecast_12m_20261103/predictions.csv')
LAGS = ['近一月销量','前两月销量','前三月销量','前四月销量','前五月销量','前六月销量']

def error_report(predictions, actual):
    if predictions.duplicated(KEY).any() or actual.duplicated(KEY).any():
        raise ValueError('Product keys must be unique in both inputs')
    joined = predictions.merge(actual,on=KEY,how='outer',validate='one_to_one',indicator=True)
    known = joined['_merge'].eq('both') & joined['销量'].notna()
    matched = joined.loc[known].copy()
    if not np.isfinite(matched['销量']).all() or matched['销量'].lt(0).any():
        raise ValueError('Actual sales must be finite and nonnegative')
    matched['误差_预测减实际'] = matched['预测月销量']-matched['销量']
    matched['绝对误差'] = matched['误差_预测减实际'].abs()
    def score(g):
        return metrics(g['销量'].reset_index(drop=True),g['预测月销量'].to_numpy()) if len(g) else None
    report = {'predicted_products':len(predictions),'actual_product_keys':len(actual),
        'matched_known_actual':len(matched),
        'predicted_without_actual_key':int(joined['_merge'].eq('left_only').sum()),
        'predicted_with_missing_actual_sales':int((joined['_merge'].eq('both') & joined['销量'].isna()).sum()),
        'actual_without_prediction_key':int(joined['_merge'].eq('right_only').sum()),
        'known_actual_sales_without_prediction':float(joined.loc[joined['_merge'].eq('right_only'),'销量'].sum()),
        'overall':score(matched),
        'by_site':{str(k):score(g) for k,g in matched.groupby('站点')},
        'by_actual_sales':{name:score(matched.loc[mask]) for name,mask in {
            'zero':matched['销量'].eq(0),'1_20':matched['销量'].between(1,20),
            '21_100':matched['销量'].between(21,100),'101_plus':matched['销量'].gt(100)}.items()}}
    return joined,matched,report

def main():
    if ROOT.exists() and any(ROOT.iterdir()):
        raise ValueError('Output already exists')
    ROOT.mkdir(parents=True,exist_ok=True)
    dtype={k:str for k in KEY}
    monthly=pd.read_csv(RAW/'monthly_merged.csv',dtype=dtype)
    prediction_hash=hashlib.sha256(PREDICTIONS.read_bytes()).hexdigest()
    try:
        predictions=pd.read_csv(PREDICTIONS,dtype=dtype)
        prediction_encoding='utf-8'
    except UnicodeDecodeError:
        predictions=pd.read_csv(PREDICTIONS,dtype=dtype,encoding='gb18030')
        prediction_encoding='gb18030'
    predictions=predictions.loc[pd.to_numeric(predictions['距初始起点月数']).eq(1)].copy()
    if len(predictions)!=12044:
        raise ValueError('Frozen September prediction universe changed')
    predictions['目标年月']='2026-09'
    predictions['当前年月']='2026-08'
    actual=monthly.loc[monthly['年月'].eq('2026-09'),KEY+['销量','月末库存']]
    joined,matched,report=error_report(predictions,actual)
    joined.to_csv(ROOT/'september_alignment.csv',index=False,encoding='utf-8-sig')
    matched.to_csv(ROOT/'september_errors.csv',index=False,encoding='utf-8-sig')
    matched.nlargest(100,'绝对误差').to_csv(ROOT/'top100_errors.csv',index=False,encoding='utf-8-sig')
    report['frozen_prediction_sha256']=prediction_hash
    report['prediction_encoding']=prediction_encoding
    report['status']='August-origin forecast scored against September actuals; before retraining'
    (ROOT/'september_evaluation.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    raw=pd.read_csv(RAW/'training.csv',dtype=dtype)
    raw=raw.loc[raw['预测距离'].isin([1,2,3])].copy()
    keep=raw[LAGS].fillna(0).ne(0).any(axis=1)
    clean=raw.loc[keep].copy()
    clean.to_csv(ROOT/'training_cleaned.csv',index=False,encoding='utf-8-sig')
    print(f'cleaned_rows={len(clean)} removed_zero_history={int((~keep).sum())}',flush=True)
    enriched=augment_asof(clean,monthly)
    enriched.to_csv(ROOT/'training.csv',index=False,encoding='utf-8-sig')
    # Detect revisions to past history in the replacement workbook.
    old=pd.read_csv('outputs/sales_training_202401_202608/monthly_merged.csv',dtype=dtype)
    history=old[KEY+['年月','销量','月末库存']].merge(monthly[KEY+['年月','销量','月末库存']],
        on=KEY+['年月'],suffixes=('_old','_new'),how='inner',validate='one_to_one')
    revisions={}
    for name in ['销量','月末库存']:
        a,b=history[name+'_old'],history[name+'_new']
        revisions[name]=int((~(a.eq(b)|(a.isna()&b.isna()))).sum())
    manifest={'source_workbook':'data/每月数据对比表-美国+欧洲21.9-26.9.xlsx',
        'feature_count':26,'training_rows':len(enriched),'removed_zero_history_rows':int((~keep).sum()),
        'label_through':'2026-09','training_current_month_max':str(enriched['当前年月'].max()),
        'cleaning_rule':'retain if any of six lagged sales is nonzero; do not use target for filtering',
        'historical_revisions_on_common_product_months':revisions,
        'prediction_input_unchanged':hashlib.sha256(PREDICTIONS.read_bytes()).hexdigest()==prediction_hash}
    (ROOT/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
    m=report['overall']
    lines=['# 9月历史预测与实际误差分析','',
        f'原预测为2026-08起点、2026-09目标月。有效匹配产品：{len(matched):,}。',
        f'实际缺失：{report["predicted_with_missing_actual_sales"]}；预测键未找到：{report["predicted_without_actual_key"]}；实际新增键：{report["actual_without_prediction_key"]}。',
        f'WAPE：{m["wape"]:.2%}；Bias：{m["bias"]:.2%}；MAE：{m["mae"]:.3f}；RMSE：{m["rmse"]:.3f}。',
        f'匹配产品实际合计：{m["actual_total"]:.2f}；预测合计：{m["predicted_total"]:.2f}。','',
        '|站点|WAPE|Bias|实际销量|预测销量|','|---|---:|---:|---:|---:|']
    for site,v in report['by_site'].items():
        lines.append(f'|{site}|{v["wape"]:.2%}|{v["bias"]:.2%}|{v["actual_total"]:.0f}|{v["predicted_total"]:.0f}|')
    lines+=['','空白实际值不按零销量处理；未匹配产品单列，不计入可比误差。',
        '预测冻结文件不改写，重训模型不会用于重算本次9月预测。',
        '原预测虽早于本次9月数据导入，但生成时间为2026-11-03，因此属于历史预测核对，不是9月前实际部署的前瞻盲测。',
        f'训练样本：{len(enriched):,}；旧月份数据修订计数：{revisions}。']
    (ROOT/'report.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    print(json.dumps({'training_rows':len(enriched),'september_metrics':m,'historical_revisions':revisions},ensure_ascii=True),flush=True)

if __name__=='__main__':
    main()
