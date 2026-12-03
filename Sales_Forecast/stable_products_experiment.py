"""Origin-safe stable product dataset and matched specialist experiment."""
import hashlib
import json
import time
from pathlib import Path
import numpy as np
import pandas as pd
from sales_model import TARGET, prepare, encode, metrics
from historical_features import EXTRA_FEATURES
from train_high_velocity_expert import CV_ORIGINS, HOLDOUT, strict_split, fit_models, model_predictions
from high_velocity_expert import select_blend, blend_predictions as expert_blend
from train_tree_ensemble import fit_xgboost_component, build_metadata
from tree_ensemble import select_weight_table, lookup_weights, blend_predictions, predict_tree_ensemble
from xgboost_sales_model import encode_xgboost

KEY = ['asin', '自定义sku', '站点']
OUTPUT = Path('outputs/stable_products_experiment_20261006')

def eligibility(samples, monthly):
    monthly = monthly.copy()
    monthly['_month'] = pd.PeriodIndex(monthly['年月'], freq='M').asi8
    if monthly.duplicated(KEY+['_month']).any():
        raise ValueError('Duplicate monthly product keys')
    lookup = {tuple(row[:3])+(row[3],): row[4]
              for row in monthly[KEY+['_month','销量']].itertuples(index=False, name=None)}
    cache = {}
    rows = []
    for row in samples[KEY+['当前年月']].itertuples(index=False, name=None):
        key = tuple(row[:3])
        origin = pd.Period(row[3], freq='M').ordinal
        token = key+(origin,)
        if token not in cache:
            values = np.array([lookup.get(key+(origin-j,), np.nan) for j in range(12)], dtype=float)
            valid = bool(np.isfinite(values).all() and (values > 0).all())
            cv = float(values.std(ddof=1)/values.mean()) if valid else np.nan
            cache[token] = (valid, valid and cv <= .5, cv)
        rows.append(cache[token])
    return pd.DataFrame(rows, columns=['eligible','low_variation','history_cv'], index=samples.index)

def fit_components(train, valid, features, lp, xp):
    lx, ls = encode(train, features)
    lv, _ = encode(valid, features, ls)
    lf = lx.copy(); lf[TARGET] = train[TARGET].to_numpy()
    lm = fit_models(lf, features, lp, 8)
    parts = model_predictions(lm, lv)
    xx, xs = encode_xgboost(train, features)
    xv, _ = encode_xgboost(valid, features, xs)
    xf = xx.copy(); xf[TARGET] = train[TARGET].to_numpy()
    xm = fit_xgboost_component(xf, features, xp, 8)
    parts['xgboost_prediction'] = np.maximum(0, xm.predict(xv))
    return parts, lm, xm, ls, xs

def assemble(parts, data, origin):
    part = data[KEY+['当前年月','预测距离','目标月']].copy()
    part['row_id'] = data.index
    part['target'] = data[TARGET].to_numpy()
    part['origin'] = origin
    for name, values in parts.items():
        part[name] = values
    return part

def select_pipeline(rows):
    cv = rows.loc[rows.origin.isin(CV_ORIGINS)].reset_index(drop=True)
    chosen = select_blend(cv)
    blend = {k: chosen[k] for k in ('strength','power')}
    rows = rows.copy()
    rows['lightgbm_prediction'] = expert_blend(rows.base_prediction, rows.expert_prediction,
        rows.gate_probability, blend['strength'], blend['power'])
    table = select_weight_table(rows.loc[rows.origin.isin(CV_ORIGINS)].reset_index(drop=True))
    rows['prediction'] = blend_predictions(rows.lightgbm_prediction, rows.xgboost_prediction,
        lookup_weights(rows, rows.gate_probability, table))
    return rows, blend, table

def score(frame, col):
    if frame.empty:
        return None
    return metrics(frame.target.reset_index(drop=True), frame[col].to_numpy())

def compare(frame):
    result = {'general': score(frame, 'general_prediction'),
              'specialist': score(frame, 'specialist_prediction'),
              'products': len(frame[KEY].drop_duplicates())}
    for name, columns in [('horizons',['预测距离']),('sites',['站点']),('folds',['origin'])]:
        result[name] = {str(k): {'general':score(g,'general_prediction'),
                               'specialist':score(g,'specialist_prediction')}
                        for k,g in frame.groupby(columns[0])}
    result['high_21_plus'] = {'general':score(frame.loc[frame.target>20],'general_prediction'),
                            'specialist':score(frame.loc[frame.target>20],'specialist_prediction')}
    result['low_variation'] = {'general':score(frame.loc[frame.low_variation],'general_prediction'),
                              'specialist':score(frame.loc[frame.low_variation],'specialist_prediction')}
    return result

def main():
    started = time.monotonic()
    if OUTPUT.exists():
        raise ValueError('Experiment output already exists')
    OUTPUT.mkdir(parents=True)
    source = Path('outputs/feature_training_1_3_20260922/training.csv')
    monthly_path = Path('outputs/sales_training_202401_202608/monthly_merged.csv')
    hashes = {str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in (source,monthly_path)}
    raw = pd.read_csv(source,dtype={k:str for k in KEY})
    raw = raw.loc[raw['预测距离'].isin([1,2,3])].copy()
    monthly = pd.read_csv(monthly_path,dtype={k:str for k in KEY})
    flags = eligibility(raw, monthly)
    stable_raw = raw.loc[flags.eligible].copy()
    stable_raw.to_csv(OUTPUT/'training.csv',index=False,encoding='utf-8-sig')
    listing = raw[KEY+['当前年月']].join(flags).drop_duplicates(KEY+['当前年月'])
    listing.to_csv(OUTPUT/'eligibility.csv',index=False,encoding='utf-8-sig')
    data, fs = prepare(raw)
    features = [f for f in fs if f not in set(EXTRA_FEATURES.values())]
    stable = data.loc[flags.eligible].copy()
    meta = json.loads(Path('outputs/lightgbm_xgboost_ensemble_1_3_20260928_v2/metadata.json').read_text(encoding='utf-8'))
    lp, xp = meta['lightgbm_parameters'], meta['xgboost_parameters']
    print(f'DATASET total={len(data)} stable={len(stable)} features={len(features)}',flush=True)
    general_rows, specialist_rows = [], []
    for origin in (*CV_ORIGINS,HOLDOUT):
        gt, gv = strict_split(data, origin)
        st, sv = strict_split(stable, origin)
        print(f'{origin}: general_train={len(gt)} specialist_train={len(st)} stable_test={len(sv)}',flush=True)
        gp, *_ = fit_components(gt,gv,features,lp,xp)
        sp, *_ = fit_components(st,sv,features,lp,xp)
        general_rows.append(assemble(gp,gv,origin))
        specialist_rows.append(assemble(sp,sv,origin))
        print(f'{origin}: DONE',flush=True)
    general, gb, gw = select_pipeline(pd.concat(general_rows,ignore_index=True))
    specialist, sb, sw = select_pipeline(pd.concat(specialist_rows,ignore_index=True))
    match = specialist.rename(columns={'prediction':'specialist_prediction'}).merge(
        general[['row_id','origin','target','prediction']].rename(columns={'prediction':'general_prediction'}),
        on=['row_id','origin','target'],how='left',validate='one_to_one')
    if match.general_prediction.isna().any():
        raise ValueError('Unmatched evaluation rows')
    match['low_variation'] = flags.loc[match.row_id,'low_variation'].to_numpy()
    match.to_csv(OUTPUT/'matched_predictions.csv',index=False,encoding='utf-8-sig')
    cv = match.loc[match.origin.isin(CV_ORIGINS)]
    hold = match.loc[match.origin.eq(HOLDOUT)]
    report = {'rows':len(stable),'products':len(stable[KEY].drop_duplicates()),
        'cv':compare(cv),'comparison':compare(hold),
        'general_all_cv':score(general.loc[general.origin.isin(CV_ORIGINS)],'prediction'),
        'general_all_comparison':score(general.loc[general.origin.eq(HOLDOUT)],'prediction'),
        'general_expert_blend':gb,'specialist_expert_blend':sb,
        'general_weights':gw,'specialist_weights':sw,'source_hashes':hashes}
    improvements = sum(v['specialist']['wape'] < v['general']['wape'] for v in report['cv']['folds'].values())
    report['improved_folds'] = improvements
    report['recommended'] = bool(improvements>=3 and report['cv']['specialist']['wape']<report['cv']['general']['wape'])
    report['yoy_coverage'] = {name: float(stable[name].notna().mean())
                            for name in ('去年同月销量','去年目标同月销量')}
    # Refit the specialist only after all validation choices are fixed.
    parts,lm,xm,ls,xs = fit_components(stable,stable.sample(n=min(1000,len(stable)),random_state=17),features,lp,xp)
    model_dir = OUTPUT/'model'; model_dir.mkdir()
    for name in ('base','expert','gate'):
        lm[name].booster_.save_model(str(model_dir/f'{name}_model.txt'))
    xm.save_model(model_dir/'xgboost_model.json')
    model_meta = build_metadata(features,ls,xs,sw,sb,len(stable),hashes[str(source)],lp,xp)
    model_meta['eligibility_rule'] = '12 consecutive observed months with positive sales at origin'
    model_meta['recommended'] = report['recommended']
    (model_dir/'metadata.json').write_text(json.dumps(model_meta,ensure_ascii=False,indent=2),encoding='utf-8')
    sample = stable.sample(n=min(1000,len(stable)),random_state=17)
    before = expert_blend(parts['base_prediction'],parts['expert_prediction'],parts['gate_probability'],sb['strength'],sb['power'])
    before = blend_predictions(before,parts['xgboost_prediction'],lookup_weights(sample,parts['gate_probability'],sw))
    np.testing.assert_allclose(before,predict_tree_ensemble(sample,model_dir),rtol=1e-6,atol=1e-6)
    assert all(hashlib.sha256(Path(p).read_bytes()).hexdigest()==h for p,h in hashes.items())
    report['verification'] = {'reload_equal':True,'input_unchanged':True,'matched_rows':len(match),'elapsed_seconds':time.monotonic()-started}
    (OUTPUT/'evaluation.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    lines = ['# 长期稳定产品专用模型实验','',f'稳定训练样本：{len(stable):,}；产品键：{report["products"]}。',
        '连续12个月数据完整且销量大于0；所有筛选只用预测起点及之前数据。2026-05为复用对照。','',
        '|范围|全产品模型全部测试 WAPE|全产品模型稳定测试 WAPE|专用模型稳定测试 WAPE|',
        '|---|---:|---:|---:|']
    for name, all_key in [('cv','general_all_cv'),('comparison','general_all_comparison')]:
        r=report[name]
        lines.append(f'|{name}|{report[all_key]["wape"]:.2%}|{r["general"]["wape"]:.2%}|{r["specialist"]["wape"]:.2%}|')
    lines += ['',f'专用模型改善折数：{improvements}/4；推荐使用：{report["recommended"]}。',
        '不同产品集合的WAPE受销量结构影响；专用训练收益以同一批稳定测试行比较为准。',
        '详细距离、站点、高销量、低波动及Bias指标见evaluation.json。']
    (OUTPUT/'report.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    print('\n'.join(lines),flush=True)

if __name__ == '__main__':
    main()
