import importlib.util
from pathlib import Path
import pandas as pd
import numpy as np


def core():
    spec=importlib.util.find_spec('new_product_forecast.core')
    assert spec is not None, 'new-product forecast core is not implemented'
    from new_product_forecast import core as m
    return m


def test_lifecycle_transfers_after_three_calendar_months():
    m=core()
    assert m.lifecycle('2027-01-20','2027-03')=='新品'
    assert m.lifecycle('2027-01-20','2027-04')=='成熟产品'
    assert m.lifecycle(None,'2027-04')=='年龄未知'
    assert m.lifecycle('2027-05-01','2027-04')=='未上架'


def test_canonical_counts_do_not_duplicate_sites_or_asins():
    m=core()
    p=pd.DataFrame([
      ['A','SKU1','US','2025-02-01','TY-玩具','STYLE1'],
      ['B','SKU1','UK','2025-03-01','TY-玩具','STYLE1'],
      ['C','SKU2','US','2025-04-01','TY-玩具','STYLE1'],
      ['D','PD123','US',None,None,None]],
      columns=['asin','自定义sku','站点','上架日期','类目','统一编号'])
    c=m.canonical_products(p)
    assert c[c['研发款ID']=='STYLE1']['首次上架月'].unique().tolist()==['2025-02']
    assert c.loc[c['自定义sku']=='PD123','类目'].iloc[0]=='前缀-PD'
    assert len(c.drop_duplicates('研发款ID'))==2


def test_count_forecast_does_not_read_future_and_is_nonnegative():
    m=core();h=pd.DataFrame({'类目':['A']*36,'上架月':pd.period_range('2023-01',periods=36,freq='M').astype(str),'款数':[2]*24+[999]*12})
    out=m.predict_launches(h,'2024-12',['2025-01','2025-02'],'seasonal')
    assert out['预计款数'].tolist()==[2,2]
    assert out['预计款数'].ge(0).all()


def test_missing_sales_are_excluded_zero_sales_remain_and_future_cutoff():
    m=core()
    panel=pd.DataFrame({'类目':['A']*4,'站点':['US']*4,'币种':['USD']*4,'月龄':[0]*4,'上市季节':[1]*4,'年月':['2025-01','2025-02','2025-03','2026-01'],'销量':[0,10,np.nan,9999],'销售额':[0,100,np.nan,99999]})
    est=m.curve_value(panel,'2025-12','A','US','USD',0,1)
    assert est['销量样本数']==2 and est['单款月销量']==5
    assert est['金额样本数']==2 and est['单款月销售额']==50


def test_largest_remainder_preserves_total():
    m=core();assert m.allocate_integer([1.2,1.2,1.2])==[2,1,1]
    assert sum(m.allocate_integer([0.4,0.4]))==1


def test_frozen_versions_and_missing_actuals(tmp_path):
    m=core();p=tmp_path/'v1';m.create_version(p)
    import pytest
    with pytest.raises(FileExistsError):m.create_version(p)
    f=pd.DataFrame({'ID':['a','b'],'年月':['2027-01']*2,'预测值':[10.,20.]})
    a=pd.DataFrame({'ID':['a','b'],'年月':['2027-01']*2,'实际值':[0.,np.nan]})
    r=m.replace_actuals(f,a,['ID','年月'])
    assert r['有效值'].tolist()==[0.,20.]
    assert r['值来源'].tolist()==['实际','预测（实际缺失）']


def test_cohort_panel_counts_design_once_per_site_and_preserves_missing():
    m=core()
    p=pd.DataFrame([['A','x','US','2024-01-01','T','style','USD'],['B','y','US','2024-01-01','T','style','USD']],columns=['asin','自定义sku','站点','上架日期','类目','统一编号','币种'])
    p=m.canonical_products(p)
    rows=pd.DataFrame([['A','x','US','2024-01',0,0],['B','y','US','2024-01',0,0],['A','x','US','2024-02',2,20],['B','y','US','2024-02',np.nan,np.nan]],columns=['asin','自定义sku','站点','年月','销量','销售额'])
    panel=m.cohort_panel(p,rows,'2024-02')
    us=panel[panel['站点']=='US']
    assert len(us)==2
    assert us.loc[us['月龄']==0,'销量'].iloc[0]==0
    assert pd.isna(us.loc[us['月龄']==1,'销量'].iloc[0])
    assert (panel.loc[panel['站点']=='UK','销量']==0).all()


def test_new_cohorts_mature_and_rolling_cutoff_avoids_double_counting():
    m=core()
    p=pd.DataFrame({'类目':['T'],'上架月':['2026-11'],'预计款数':[2.0]})
    curves=pd.DataFrame({'类目':['T']*3,'站点':['US']*3,'币种':['USD']*3,'月龄':[2,3,4],'上市季节':[4]*3,'年月':['2025-01','2025-02','2025-03'],'销量':[1,1,1],'销售额':[10,10,10]})
    r=m.project_cohorts(p,curves,'2025-12',['2027-01','2027-02','2027-03'],'pooled')
    us=r[r['站点']=='US']
    assert us['生命周期'].tolist()==['新品','成熟产品','成熟产品']
    assert us['预测销售额'].tolist()==[20,20,20]
    assert m.project_cohorts(p,curves,'2025-12',['2026-10'],'pooled').empty


def test_missing_launch_designs_do_not_crash_cohort_preparation():
    m=core()
    p=m.canonical_products(pd.DataFrame([['A','x','US',None,'T','style','USD']],columns=['asin','自定义sku','站点','上架日期','类目','统一编号','币种']))
    rows=pd.DataFrame([['A','x','US','2024-01',0,0]],columns=['asin','自定义sku','站点','年月','销量','销售额'])
    result=m.cohort_panel(p,rows,'2024-02')
    assert result.empty


def test_count_backtest_keeps_final_quarter_out_of_selection():
    from new_product_forecast.models import count_models
    months=pd.period_range('2023-01','2026-09',freq='M').astype(str)
    h=pd.DataFrame({'类目':['A']*len(months),'上架月':months,'款数':[2]*len(months)})
    plan,bt,chosen,hold=count_models(h,'2026-09',['2027-01'])
    assert plan['预计款数'].iloc[0]==2
    assert hold['回测起点'].unique().tolist()==['2026-06']
    assert set(bt[bt['回测用途']=='模型选择']['上架月']).isdisjoint(set(hold['上架月']))


def test_absent_member_row_is_not_a_complete_cohort_observation():
    m=core()
    p=m.canonical_products(pd.DataFrame([['A','x','US','2024-01-01','T','style','USD'],['B','y','US','2024-01-01','T','style','USD']],columns=['asin','自定义sku','站点','上架日期','类目','统一编号','币种']))
    rows=pd.DataFrame([['A','x','US','2024-01',10,100]],columns=['asin','自定义sku','站点','年月','销量','销售额'])
    r=m.cohort_panel(p,rows,'2024-01')
    assert pd.isna(r.loc[r['站点']=='US','销量'].iloc[0])
    assert pd.isna(r.loc[r['站点']=='US','销售额'].iloc[0])


def test_partial_legacy_source_sales_do_not_train_curve():
    m=core()
    p=m.canonical_products(pd.DataFrame([['A','x','US','2024-01-01','T','style','USD']],columns=['asin','自定义sku','站点','上架日期','类目','统一编号','币种']))
    rows=pd.DataFrame([['A','x','US','2024-01',10,100,1]],columns=['asin','自定义sku','站点','年月','销量','销售额','销量缺失来源行数'])
    r=m.cohort_panel(p,rows,'2024-01')
    assert pd.isna(r.loc[r['站点']=='US','销量'].iloc[0])


def test_month_rounding_preserves_each_category_annual_total():
    m=core()
    p=pd.DataFrame({'类目':['A','A','B','B'],'上架月':['2027-01','2027-02']*2,'预计款数':[1.2,1.2,1.6,1.6]})
    r=m.round_launch_plan(p)
    assert r.groupby('类目')['建议上线款数'].sum().to_dict()=={'A':2,'B':3}
