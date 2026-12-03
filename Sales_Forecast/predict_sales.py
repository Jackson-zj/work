"""Predict using the saved full-data model; input requires all 16 features."""
import argparse
from pathlib import Path
import pandas as pd
import json
from sales_model import predict, predict_grouped, predict_two_stage


def predictor_for_model_type(model_type):
    if model_type == 'horizon_grouped':
        return predict_grouped
    if model_type == 'two_stage':
        return predict_two_stage
    if model_type == 'xgboost_unified_horizon':
        from xgboost_sales_model import predict_xgboost
        return predict_xgboost
    if model_type == 'high_velocity_expert':
        from high_velocity_expert import predict_high_velocity_expert
        return predict_high_velocity_expert
    if model_type == 'lightgbm_xgboost_ensemble':
        from tree_ensemble import predict_tree_ensemble
        return predict_tree_ensemble
    return predict

if __name__ == '__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--input',required=True)
    p.add_argument('--output',required=True)
    p.add_argument('--model-dir',default='outputs/lightgbm_sales')
    a=p.parse_args()
    if Path(a.input).resolve()==Path(a.output).resolve():
        p.error('Output must not overwrite input')
    d=pd.read_csv(a.input)
    metadata=json.loads((Path(a.model_dir)/'metadata.json').read_text(encoding='utf-8'))
    model_type=metadata.get('model_type')
    predictor=predictor_for_model_type(model_type)
    d['预测月销量']=predictor(d,a.model_dir)
    Path(a.output).parent.mkdir(parents=True,exist_ok=True)
    d.to_csv(a.output,index=False,encoding='utf-8-sig')
    print(f'Saved {len(d)} predictions: {a.output}')
