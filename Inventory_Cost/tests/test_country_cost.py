import unittest
import country_cost as cc


def source(asin='B000000001',country='US',available=3,onway=2,price=1.005,shop='S1'):
    return {'ASIN':asin,'国家':country,'自定义SKU':'KIT','可用库存数量':available,'在途数量':onway,'采购单价':price,'店铺':shop,'产品名称':'产品','统计时间':'2026-11','_source_row':2}


class CountryTests(unittest.TestCase):
    def test_merge_europe_and_shops_without_shop_column(self):
        rows=cc.merge_countries([source(country='FR'),source(country='DE',shop='S2'),source(country='IT'),source(country='UK')])
        self.assertEqual(len(rows),2)
        de=next(r for r in rows if r['国家']=='DE')
        self.assertEqual(de['可用库存数量'],9)
        self.assertEqual(de['在途数量'],6)
        self.assertNotIn('店铺',de)
        self.assertEqual(cc.country_key(de),('2026-11','DE','B000000001','KIT'))

    def test_conflict_and_unknown_country_rejected(self):
        with self.assertRaises(ValueError): cc.merge_countries([source(country='FR'),source(country='DE',price=2)])
        with self.assertRaises(ValueError): cc.merge_countries([source(country='CA')])

    def test_finished_sku_only_country_isolation_and_unique_owner(self):
        rows=cc.merge_countries([source(available=1),source(asin='B000000002',available=10),source(country='DE',available=100)])
        audit=cc.assign_overseas(rows,{'US':[{'ClientSKU':'KIT','GoodNum':108},{'ClientSKU':'KIT-CHILD','GoodNum':999}], 'DE':[{'ClientSKU':'KIT','GoodNum':7}], 'UK':[]})
        bykey={(r['国家'],r['ASIN']):r for r in rows}
        self.assertEqual(bykey['US','B000000001']['海外仓库存数量'],0)
        self.assertEqual(bykey['US','B000000002']['海外仓库存数量'],108)
        self.assertEqual(bykey['DE','B000000001']['海外仓库存数量'],7)
        self.assertEqual(bykey['US','B000000001']['海外仓归属ASIN'],'B000000002')
        self.assertEqual(len(audit['unassigned']),1)
        self.assertEqual(audit['unassigned'][0]['自定义SKU'],'KIT-CHILD')

    def test_tie_stable_and_no_record_differs_from_zero(self):
        rows=cc.merge_countries([source(asin='B000000002'),source(),source(country='UK')])
        cc.assign_overseas(rows,{'US':[{'ClientSKU':'KIT','GoodNum':0}], 'DE':[], 'UK':[]})
        us=[r for r in rows if r['国家']=='US']
        self.assertTrue(all(r['海外仓归属ASIN']=='B000000001' for r in us))
        self.assertIn('并列',us[0]['海外仓归属说明'])
        uk=next(r for r in rows if r['国家']=='UK')
        self.assertNotIn('无成品SKU记录',uk['海外仓归属说明'])
        self.assertEqual(uk['海外仓库存数量'],0)

    def test_sync_uses_country_key_and_creates_correct_table(self):
        import sync_base
        from unittest.mock import patch
        rows=cc.merge_countries([source(),source(country='DE')])
        creates,updates=sync_base.plan_sync(rows,[('recUS',rows[1])])
        self.assertEqual(len(creates),1)
        self.assertEqual(updates,[('recUS',rows[1])])
        self.assertNotIn('店铺',sync_base.TEXT_FIELDS)
        def fake(command,payload=None,extra=None,include_table=True):
            self.assertFalse(include_table)
            if command=='+table-list': return {'tables':[],'total':0}
            self.assertEqual(command,'+table-create')
            self.assertIn('库存成本-国家汇总',extra)
            return {'id':'tblCOUNTRY'}
        with patch.object(sync_base,'call',side_effect=fake),patch.object(sync_base,'TABLE',sync_base.TABLE):
            self.assertEqual(sync_base.ensure_country_table(),'tblCOUNTRY')

    def test_stale_same_month_row_is_zeroed_and_previous_month_preserved(self):
        import sync_base
        active=cc.merge_countries([source()])[0]
        stale=dict(active,ASIN='B000000002',海外仓库存数量=100,海外仓占用成本=100.5)
        history=dict(stale,统计时间='2026-10')
        updates=sync_base.retirement_updates([active],[('old',stale),('history',history),('active',active)])
        self.assertEqual(len(updates),1)
        rid,row=updates[0]
        self.assertEqual(rid,'old')
        self.assertEqual(row['海外仓库存数量'],0)
        self.assertEqual(row['海外仓占用成本'],0)
        self.assertEqual(row['可用库存数量'],0)
        self.assertEqual(row['数据状态'],sync_base.RETIRED_STATUS)
        self.assertTrue(sync_base.active_key_errors([active],[('old',stale),('active',active)]))
        self.assertFalse(sync_base.active_key_errors([active],[('old',dict(stale,**row)),('history',history),('active',active)]))
