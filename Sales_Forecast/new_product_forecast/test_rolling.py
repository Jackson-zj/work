import pandas as pd
import numpy as np
from new_product_forecast.pipeline import target_year_cohorts


def test_observed_target_year_launches_remain_in_cohort_report():
    known=pd.DataFrame({'类目':['T','T'],'站点':['US','US'],'币种':['USD','USD'],'目标年月':['2027-01','2027-04'],'首次上架月':['2027-01']*2,'首次上架日期':['2027-01-01']*2,'研发款ID':['A']*2,'预测销量':[0.,20.],'预测销售额':[0.,200.],'生命周期':['新品','成熟产品']})
    future=pd.DataFrame({'类目':['T'],'站点':['US'],'币种':['USD'],'目标年月':['2027-04'],'上架月':['2027-04'],'月龄':[0],'预测销量':[10.],'预测销售额':[100.],'生命周期':['新品']})
    result=target_year_cohorts(known,future,2027)
    assert result['预测销售额'].sum()==300
    assert set(result['上架月'])=={'2027-01','2027-04'}
    assert result[result['上架月']=='2027-01']['月龄'].tolist()==[0,3]


def test_newly_known_product_pace_excludes_prelaunch_zero_months():
    from new_product_forecast.core import canonical_products
    from new_product_forecast.pipeline import known_product_projection
    k=['asin','自定义sku','站点']
    p=canonical_products(pd.DataFrame([['A','x','US','2027-02-01','T','style','USD']],columns=k+['上架日期','类目','统一编号','币种']))
    monthly=pd.DataFrame([['A','x','US','2026-12',0.,0.],['A','x','US','2027-01',0.,0.],['A','x','US','2027-02',10.,100.]],columns=k+['年月','销量','销售额'])
    base=pd.DataFrame(columns=k+['目标年月','预测月销量'])
    known_product_projection.full_baseline=base
    panel=pd.DataFrame(columns=['年月','月龄','类目','站点','币种','上市季节','销量','销售额'])
    result=known_product_projection(p,monthly,base,['2027-03'],'2027-02','2027-02',panel,'pooled')
    assert result['预测销量'].iloc[0]==10.


def test_no_postlaunch_observations_are_not_a_zero_sales_forecast():
    from new_product_forecast.core import canonical_products
    from new_product_forecast.pipeline import known_product_projection
    k=['asin','自定义sku','站点']
    p=canonical_products(pd.DataFrame([['A','x','US','2027-03-01','T','style','USD']],columns=k+['上架日期','类目','统一编号','币种']))
    monthly=pd.DataFrame([['A','x','US','2027-02',0.,0.]],columns=k+['年月','销量','销售额'])
    base=pd.DataFrame(columns=k+['目标年月','预测月销量']);known_product_projection.full_baseline=base
    panel=pd.DataFrame(columns=['年月','月龄','类目','站点','币种','上市季节','销量','销售额'])
    result=known_product_projection(p,monthly,base,['2027-04'],'2027-02','2027-03',panel,'pooled')
    assert pd.isna(result['预测销量'].iloc[0])
