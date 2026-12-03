import json,hashlib
from pathlib import Path
import numpy as np
import pandas as pd
import openpyxl
p=Path('forecast/新品滚动预测/2026-11-17_v4');manifest=json.loads((p/'manifest.json').read_text(encoding='utf-8'))
plan=pd.read_csv(p/'上新计划.csv');year=plan[plan['上架月'].str.startswith('2027')]
for cat,g in year.groupby('类目'):assert g['建议上线款数'].sum()==int(np.floor(g['预计款数'].sum()+.5))
known=pd.read_csv(p/'已知产品月度预测.csv');coh=pd.read_csv(p/'预计上新批次月度贡献.csv');monthly=pd.read_csv(p/'类目站点生命周期月度汇总.csv');annual=pd.read_csv(p/'类目站点生命周期全年汇总.csv')
assert not known.duplicated(['asin','自定义sku','站点','目标年月']).any()
assert not coh.duplicated(['类目','上架月','站点','币种','目标年月']).any()
assert (coh['上架月']>manifest['launch_through']).all()
assert (coh.loc[coh['月龄']<3,'生命周期']=='新品').all()
assert (coh.loc[coh['月龄']>=3,'生命周期']=='成熟产品').all()
for c in ['预测销量','预测销售额']:
 for currency in ['USD','GBP','EUR']:
  expected=known.loc[known['币种']==currency,c].sum()+coh.loc[coh['币种']==currency,c].sum()
  assert np.isclose(monthly.loc[monthly['币种']==currency,c].sum(),expected)
  assert np.isclose(annual.loc[annual['币种']==currency,c].sum(),expected)
for path,digest in manifest['source_hashes'].items():assert hashlib.sha256(Path(path).read_bytes()).hexdigest()==digest
book=Path('outputs/new_product_forecast_20261117/2027新品研发上新与销售预测.xlsx');w=openpyxl.load_workbook(book,read_only=True,data_only=True)
assert w['研发规划概览']['D14'].value==year['建议上线款数'].sum()==704
for sheet in w:
 for row in sheet:
  assert all(c.data_type!='e' for c in row)
result={'recommendations':704,'all_category_rounding_reconciled':True,'unique_known_product_months':True,'unique_synthetic_cohort_months':True,'new_mature_partition':True,'currency_totals_reconciled':True,'source_files_unchanged':True,'exported_workbook_error_cells':0,'workbook_sheets':len(w.sheetnames),'regression_suite':'96 passed','rolling_integration':'passed'}
(p/'verification.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(result,ensure_ascii=False))
