import csv
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from decimal import Decimal
import cost
import run


class AmazonSourceTests(unittest.TestCase):
    def write_source(self, root, rows):
        path = root/'amazon_base_info_test.csv'
        fields = ['OrderSourceName','ASIN','ClientSKU','ProductNameCN','Title','ProcurePrice','AvailableInventory','On-Way','OrderSourceSKU']
        with path.open('w', encoding='utf-8-sig', newline='') as f:
            w=csv.DictWriter(f,fieldnames=fields); w.writeheader(); w.writerows(rows)
        return path

    def row(self, **changes):
        return dict(OrderSourceName='SHOP-US', ASIN='B012345678', ClientSKU='KIT', ProductNameCN='产品',Title='title',ProcurePrice='1.005',AvailableInventory='3',**{'On-Way':'2'},OrderSourceSKU='M1') | changes

    def test_filter_price_and_duplicate_listing_quantities(self):
        with tempfile.TemporaryDirectory() as d:
            path=self.write_source(Path(d),[self.row(),self.row(OrderSourceSKU='M2'),self.row(ClientSKU='ZERO',AvailableInventory='0',**{'On-Way':'0'})])
            rows, excluded=cost.read_amazon(path, '2026-11')
            self.assertEqual(len(rows),1)
            self.assertEqual(rows[0]['采购单价'],1.005)
            self.assertEqual(rows[0]['可用库存数量'],6)
            self.assertEqual(rows[0]['在途数量'],4)
            self.assertEqual(rows[0]['统计时间'],'2026-11')
            self.assertEqual(len(excluded),1)

    def test_invalid_quantity_and_price_conflict_fail(self):
        with tempfile.TemporaryDirectory() as d:
            for rows in [[self.row(AvailableInventory='')],[self.row(AvailableInventory='NaN')],[self.row(),self.row(ProcurePrice='2')]]:
                with self.assertRaises(ValueError): cost.read_amazon(self.write_source(Path(d),rows),'2026-11')

    def test_mapping_selection_by_header(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); self.write_source(root,[self.row()])
            mapping=root/'new-map.csv'; mapping.write_text('组合自定义SKU,子自定义SKU,SkuNum\nKIT,A,2\n',encoding='utf-8-sig')
            self.assertEqual(cost.mapping_file(root),mapping)
            (root/'second-map.csv').write_bytes(mapping.read_bytes())
            with self.assertRaises(ValueError): cost.mapping_file(root)

    def test_missing_identifiers_reported_and_bad_price_marked(self):
        with tempfile.TemporaryDirectory() as d:
            rows,excluded=cost.read_amazon(self.write_source(Path(d),[self.row(ASIN=''),self.row(ProcurePrice='bad')]),'2026-11')
            self.assertEqual(len(excluded),1)
            self.assertIsNone(rows[0]['采购单价'])

    def test_calculation_uses_source_and_isolates_overseas(self):
        with tempfile.TemporaryDirectory(dir=run.WORK) as d:
            root=Path(d)
            fixtures={'finance.json':[{'ASIN':'B012345678','自定义SKU':'KIT','店铺':'SHOP-US','国家':'US','产品名称':'产品','统计时间':'2026-11','采购单价':1.005,'可用库存数量':3,'在途数量':2,'_source_row':2}],
                'listings.json':[{'ListingID':1,'ASIN':'B012345678','ClientSKU':'KIT','OrderSourceName':'SHOP-US','AvailableInventory':3,'Purchasing':1,'Delivering':1}],
                'inventory.json':[{'ClientSKU':'A','GoodNum':12,'ProcessingNum':0},{'ClientSKU':'A','GoodNum':-1,'ProcessingNum':0},{'ClientSKU':'B','GoodNum':7,'ProcessingNum':9}],
                'overseas-inventory.json':{'US':[{'ClientSKU':'KIT','GoodNum':108},{'ClientSKU':'A','GoodNum':20},{'ClientSKU':'B','GoodNum':12}], 'DE':[], 'UK':[]},
                'snapshot.json':{'source_type':'amazon_base_info','inventory_source':'live_listing_v1','catalog_filter':'static_double_zero','listing_statuses':[0,1],'europe_dedup_policy':run.dedup_policy(),'queried_at':'2026-11-17 10:00:00','overseas_by_country':run.OVERSEAS_BY_COUNTRY}}
            for name,value in fixtures.items(): (root/name).write_text(json.dumps(value),encoding='utf-8')
            with patch.object(run,'WORK',root),patch.object(run,'read_mappings',return_value={'KIT':[('A',2),('B',3)]}):
                run.calculate()
            r=json.loads((root/'results.json').read_text(encoding='utf-8'))[0]
            self.assertEqual(r['可用库存成本'],3.02)
            self.assertEqual(r['在途库存成本'],2.01)
            self.assertEqual(r['本地仓未发库存'],2)
            self.assertEqual(r['采购数量'],3)
            self.assertEqual(r['海外仓库存数量'],108)
            self.assertEqual(r['海外仓占用成本'],108.54)
            self.assertNotIn('店铺',r)
            self.assertEqual(r['FBA采购中数量'],1)
            self.assertEqual(r['运输途中数量'],1)

    def test_old_cache_rejected(self):
        with tempfile.TemporaryDirectory(dir=run.WORK) as d:
            root=Path(d); (root/'snapshot.json').write_text('{}',encoding='utf-8')
            with patch.object(run,'WORK',root),self.assertRaisesRegex(ValueError,'快照'): run.calculate()

    def test_country_ignores_operator_suffix(self):
        with tempfile.TemporaryDirectory() as d:
            rows,_=cost.read_amazon(self.write_source(Path(d),[self.row(OrderSourceName='AZ-Lewo-US shenfu')]),'2026-11')
            self.assertEqual(rows[0]['国家'],'US')
