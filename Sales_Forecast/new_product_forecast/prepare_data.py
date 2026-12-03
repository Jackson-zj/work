from pathlib import Path
from new_product_forecast.source import load_data
from new_product_forecast.core import cohort_panel,launch_history
import json
p,m,a=load_data('.', 'outputs/new_product_forecast_cache')
p.to_pickle('outputs/new_product_forecast_cache/products.pkl');m.to_pickle('outputs/new_product_forecast_cache/monthly.pkl')
print(json.dumps(a,ensure_ascii=False),flush=True)
Path('outputs/new_product_forecast_cache/source_audit.json').write_text(json.dumps(a,ensure_ascii=False,indent=2),encoding='utf-8')
print(p.drop_duplicates('研发款ID').groupby(p.drop_duplicates('研发款ID')['首次上架月'].str[:4]).size().to_string(),flush=True)
panel=cohort_panel(p,m,'2026-08');panel.to_pickle('outputs/new_product_forecast_cache/panel.pkl');print('panel',len(panel),flush=True)
