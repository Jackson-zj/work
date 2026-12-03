import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import child_detail


class ChildDetailTests(unittest.TestCase):
    def test_current_inventory_sums_warehouses_and_preserves_unknown(self):
        with tempfile.TemporaryDirectory(dir=child_detail.ROOT/'work') as folder:
            root = Path(folder)
            (root/'work').mkdir()
            (root/'data').mkdir()
            (root/'data/map.csv').write_text('组合自定义SKU,子自定义SKU,SkuNum\nKIT,A,1\nKIT,B,1\nKIT,C,1\n', encoding='utf-8')
            fixtures = {
                'finance.json': [{'自定义SKU':'KIT'}],
                'snapshot.json': {'queried_at':'2026-10-21 15:42:10'},
                'inventory.json': [
                    {'ClientSKU':'A','WareHouseName':'W1','GoodNum':7,'ProcessingNum':2},
                    {'ClientSKU':'A','WareHouseName':'W2','GoodNum':4,'ProcessingNum':3},
                    {'ClientSKU':'B','WareHouseName':'W1','GoodNum':0,'ProcessingNum':0}]}
            for name, value in fixtures.items():
                (root/'work'/name).write_text(json.dumps(value), encoding='utf-8')
            with patch.object(child_detail, 'ROOT', root):
                rows, _ = child_detail.prepare()
            by_sku = {r['子自定义SKU']:r for r in rows}
            self.assertEqual(by_sku['A'].get('当前库存'), 11)
            self.assertEqual(by_sku['A']['采购中数量'], 5)
            self.assertEqual(by_sku['B'].get('当前库存'), 0)
            self.assertIsNone(by_sku['C'].get('当前库存'))
            (root/'work/snapshot.json').write_text(json.dumps({'queried_at':'2026-11-17','mapping_file':'old-map.csv'}),encoding='utf-8')
            with patch.object(child_detail,'ROOT',root),self.assertRaisesRegex(ValueError,'映射'):
                child_detail.prepare()
