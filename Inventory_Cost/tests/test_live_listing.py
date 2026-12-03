import unittest
import tempfile
from pathlib import Path
import cost
from live_listing import hydrate_listings


def catalog(asin='B000000001',shop='S-US',sid='1'):
    return {'ASIN':asin,'自定义SKU':'KIT','店铺':shop,'国家':'US','采购单价':2,'统计时间':'2026-11','产品名称':'KIT','_source_row':2,'_order_source_id':sid,'可用库存数量':999,'在途数量':999}


def listing(ident=1,**changes):
    return {'ListingID':ident,'ASIN':'B000000001','ClientSKU':'KIT','OrderSourceID':1,'OrderSourceName':'S-US','AvailableInventory':3,'Purchasing':4,'Delivering':5}|changes


class LiveTests(unittest.TestCase):
    def test_query_online_and_offline_with_independent_pagination(self):
        from live_listing import query_listing_batches
        calls=[]
        def post(path,body):
            value=body['input'];calls.append((value['status'],value['pageIndex']))
            status,page=value['status'],value['pageIndex']
            batch=[listing(ident=status*10+page,Status=status)]
            return {'data':{'RecordCount':2 if status==0 else 1,'AmazonBaseInfomationList':batch}}
        rows=query_listing_batches(post,1536,['B000000001'],progress=lambda _:None)
        self.assertEqual(calls,[(0,1),(0,2),(1,1)])
        self.assertEqual(len(rows),3)
        self.assertEqual({r['Status'] for r in rows},{0,1})

    def test_online_and_offline_same_country_both_included(self):
        from country_cost import merge_countries
        rows,_=hydrate_listings([catalog(shop='S-DE',sid='1')|{'国家':'DE'},catalog(shop='S-IT',sid='2')|{'国家':'IT'}],
            [listing(Status=0,AvailableInventory=860),listing(2,Status=1,OrderSourceID=2,AvailableInventory=334)])
        merged=merge_countries(rows)
        self.assertEqual(len(merged),1)
        self.assertEqual(merged[0]['可用库存数量'],1194)
        self.assertEqual(merged[0]['在途数量'],18)

    def test_cache_requires_static_prefilter_policy(self):
        import run,json
        from unittest.mock import patch
        with tempfile.TemporaryDirectory(dir=run.WORK) as d:
            root=Path(d)
            (root/'snapshot.json').write_text(json.dumps({'source_type':'amazon_base_info','inventory_source':'live_listing_v1','overseas_by_country':run.OVERSEAS_BY_COUNTRY}),encoding='utf-8')
            with patch.object(run,'WORK',root),self.assertRaisesRegex(ValueError,'快照'): run.calculate()

    def test_live_fields_replace_static_and_listing_dedup_and_shop_isolation(self):
        rows,audit=hydrate_listings([catalog()],[listing(),listing(),listing(2,OrderSourceID=2,AvailableInventory=900)])
        r=rows[0]
        self.assertEqual(r['可用库存数量'],3)
        self.assertEqual(r['FBA采购中数量'],4)
        self.assertEqual(r['运输途中数量'],5)
        self.assertEqual(r['在途数量'],9)
        self.assertEqual(r['采购单价'],2)

    def test_missing_listing_unknown_and_conflicting_listing_rejected(self):
        rows,audit=hydrate_listings([catalog()],[])
        self.assertIsNone(rows[0]['可用库存数量'])
        self.assertIsNone(rows[0]['在途数量'])
        self.assertTrue(rows[0]['_listing_missing'])
        self.assertEqual(len(audit['unmatched']),1)
        with self.assertRaises(ValueError): hydrate_listings([catalog()],[listing(),listing(AvailableInventory=100)])

    def test_catalog_ignores_static_quantity_and_keeps_zero(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'source.csv'
            p.write_text('OrderSourceID,OrderSourceName,ASIN,ClientSKU,ProcurePrice,AvailableInventory,On-Way\n1,S-US,B000000001,KIT,2,0,0\n',encoding='utf-8')
            rows,_=cost.read_amazon(p,'2026-11',catalog_only=True)
            self.assertEqual(len(rows),1)
            hydrated,_=hydrate_listings(rows,[listing()])
            self.assertEqual(hydrated[0]['可用库存数量'],3)
            filtered,excluded=cost.read_amazon(p,'2026-11',catalog_only=True,skip_static_zero=True)
            self.assertEqual(filtered,[])
            self.assertEqual(len(excluded),1)

    def test_country_live_zero_filter_and_unknown_not_counted_as_zero(self):
        from country_cost import merge_countries,assign_overseas
        rows,_=hydrate_listings([catalog(),catalog('B000000002')],[listing(AvailableInventory=0,Purchasing=0,Delivering=0)])
        merged=merge_countries(rows)
        self.assertEqual(len(merged),1)
        self.assertEqual(merged[0]['ASIN'],'B000000002')
        audit=assign_overseas(merged,{'US':[{'ClientSKU':'KIT','GoodNum':10}],'DE':[],'UK':[]})
        self.assertIsNone(merged[0]['海外仓库存数量'])
        self.assertEqual(len(audit['deferred']),1)

    def test_no_overseas_record_is_normal_zero(self):
        from country_cost import merge_countries,assign_overseas
        rows,_=hydrate_listings([catalog()],[listing()])
        rows=merge_countries(rows)
        assign_overseas(rows,{'US':[],'DE':[],'UK':[]})
        self.assertEqual(rows[0]['海外仓库存数量'],0)
        self.assertNotIn('无成品SKU记录',rows[0]['海外仓归属说明'])
        multiple,_=hydrate_listings([catalog(),catalog('B000000002')],[listing(),listing(2,ASIN='B000000002')])
        multiple=merge_countries(multiple)
        assign_overseas(multiple,{'US':[],'DE':[],'UK':[]})
        self.assertTrue(all(not r.get('_overseas_allocated_elsewhere') for r in multiple))
