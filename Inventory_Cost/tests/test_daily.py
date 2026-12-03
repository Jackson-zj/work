import tempfile
import unittest
from pathlib import Path
import cost
import json
from unittest.mock import patch
import run


class FinanceFileTests(unittest.TestCase):
    def test_calculate_local_stock_and_cost_across_warehouses(self):
        with tempfile.TemporaryDirectory(dir=run.WORK) as directory:
            root = Path(directory)
            fixtures = {
                'finance.json': [{'ASIN':'B012345678','自定义SKU':'KIT','店铺':'S:US','国家':'US','统计时间':'2026-08','采购单价':1.005,'可用库存数量':0,'在途数量':1,'_source_row':2}],
                'listings.json': [{'ListingID':1,'ASIN':'B012345678','ClientSKU':'KIT','OrderSourceName':'S:US','AvailableInventory':0,'Purchasing':1,'Delivering':0}],
                'inventory.json': [
                    {'ClientSKU':'A','GoodNum':5,'ProcessingNum':0},
                    {'ClientSKU':'A','GoodNum':6,'ProcessingNum':0},
                    {'ClientSKU':'B','GoodNum':7,'ProcessingNum':9}],
                'overseas-inventory.json': {'US':[], 'DE':[], 'UK':[]},
                'snapshot.json': {'source_type':'amazon_base_info','inventory_source':'live_listing_v1','catalog_filter':'static_double_zero','listing_statuses':[0,1],'europe_dedup_policy':run.dedup_policy(),'overseas_by_country':run.OVERSEAS_BY_COUNTRY,'queried_at':'2026-10-21 10:00:00'}}
            for name, value in fixtures.items():
                (root/name).write_text(json.dumps(value), encoding='utf-8')
            with patch.object(run, 'WORK', root), patch.object(run, 'read_mappings', return_value={'KIT':[('A',2),('B',3)]}):
                run.calculate()
            result = json.loads((root/'results.json').read_text(encoding='utf-8'))[0]
            self.assertEqual(result.get('本地仓未发库存'), 2)
            self.assertEqual(result.get('本地仓未发库存成本'), 2.01)
            self.assertEqual(result['采购数量'], 3)
            self.assertEqual(result['采购成本'], 3.02)
            self.assertEqual(result['海外仓库存数量'],0)
            self.assertEqual(result['海外仓占用成本'],0)
            self.assertEqual(result['数据状态'],'正常')

    def test_ignores_excel_lock_file(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / '~$finance.xlsx').touch()
            source = root / 'finance.xlsx'
            source.touch()
            self.assertEqual(cost.finance_file(root), source)

    def test_rejects_missing_or_ambiguous_source(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / '~$finance.xlsx').touch()
            with self.assertRaises(ValueError):
                cost.finance_file(root)
            (root / 'one.xlsx').touch()
            (root / 'two.xlsx').touch()
            with self.assertRaises(ValueError):
                cost.finance_file(root)
