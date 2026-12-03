import unittest
from decimal import Decimal
import tempfile
from pathlib import Path
from cost import purchase_quantity, match_listings, money, normalize_shop, unique_records

class CostTests(unittest.TestCase):
    def test_purchase_completes_stocked_children(self):
        mappings = {'KIT': [('A', 2), ('B', 3)]}
        self.assertEqual(purchase_quantity('KIT', mappings, {'A': 0, 'B': 9}, {'A': 10, 'B': 0}), 3)

    def test_purchase_subtracts_existing_complete_sets(self):
        mappings = {'KIT': [('A', 2), ('B', 3)]}
        self.assertEqual(purchase_quantity('KIT', mappings, {'A': 0, 'B': 9}, {'A': 11, 'B': 7}), 3)

    def test_new_purchase_rule_preserves_missing_and_single(self):
        mappings = {'KIT': [('A', 2), ('B', 3)]}
        self.assertIsNone(purchase_quantity('KIT', mappings, {}, {}))
        self.assertEqual(purchase_quantity('KIT', mappings, {'A': 3}, {'A': 3}), 2)
        self.assertEqual(purchase_quantity('A', {}, {'A': 3}, {'A': 20}), 3)

    def test_bottleneck_and_case(self):
        self.assertEqual(purchase_quantity('kit', {'KIT': [('A', 2), ('B', 3)]}, {'A': 11, 'B': 20}), 5)
    def test_missing_child_is_excluded(self):
        self.assertEqual(purchase_quantity('KIT', {'KIT': [('A', 2), ('B', 1)]}, {'A': 11}), 5)
    def test_present_zero_child_still_limits_combination(self):
        self.assertEqual(purchase_quantity('KIT', {'KIT': [('A', 2), ('B', 1)]}, {'A': 11,'B': 0}), 0)
    def test_all_children_missing_is_unknown(self):
        self.assertIsNone(purchase_quantity('KIT', {'KIT': [('A', 2), ('B', 1)]}, {}))
    def test_single_product(self):
        self.assertEqual(purchase_quantity('a', {}, {'A': 13}), 13)
    def test_unkeyed_mapping_rows_are_excluded(self):
        from cost import read_mappings
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1]/'work') as folder:
            path=Path(folder)/'map.csv'
            path.write_text('组合自定义SKU\t子自定义SKU\tSkuNum\n\tA\t1\nKIT\tA\t2\n',encoding='utf-8')
            self.assertEqual(read_mappings(path), {'KIT':[('A',Decimal(2))]})
    def test_shop_alias_retains_sku_isolation(self):
        source={'ASIN':'B012345678','自定义SKU':'A','店铺':'S:US'}
        rows=[dict(ASIN='B012345678',ClientSKU=k,OrderSourceName='Alias-US',ListingID=i) for i,k in [(1,'A'),(2,'B')]]
        self.assertEqual([r['ListingID'] for r in match_listings(source,rows,{'S:US':'Alias-US'})],[1])
    def test_changed_sku_requires_exact_asin_shop_msku(self):
        source={'ASIN':'B012345678','自定义SKU':'OLD','店铺':'S:US','_msku':'merchant1'}
        rows=[dict(ASIN='B012345678',ClientSKU='NEW',OrderSourceName='Alias-US',OrderSourceSKU='merchant1',ListingID=1)]
        self.assertEqual([r['ListingID'] for r in match_listings(source,rows,{'S:US':'Alias-US'})],[1])
        source['_msku']='other'
        self.assertEqual(match_listings(source,rows,{'S:US':'Alias-US'}),[])
    def test_shop_normalization(self):
        self.assertEqual(normalize_shop('AZ-乐沃欧洲-Atoylink:DE'), normalize_shop('AZ-乐沃欧洲-Atoylink-DE'))
    def test_shop_and_country_isolation_and_dedup(self):
        source = {'ASIN':'B012345678', '自定义SKU':'a', '店铺':'AZ-乐沃欧洲-Atoylink:DE'}
        rows = [dict(ASIN='B012345678', ClientSKU='A', OrderSourceName=n, ListingID=i) for i,n in [(1,'AZ-乐沃欧洲-Atoylink-DE'), (2,'AZ-乐沃欧洲-Atoylink-UK'), (3,'AZ-其他-DE')]]
        self.assertEqual([x['ListingID'] for x in match_listings(source, rows + rows[:1])], [1])
    def test_money(self):
        self.assertEqual(money(3, Decimal('1.005')), 3.02)
    def test_duplicate_conflict(self):
        row={'ASIN':'B012345678','自定义SKU':'A','店铺':'S:US','统计时间':'2026-08','采购单价':1}
        with self.assertRaises(ValueError): unique_records([row,dict(row,采购单价=2)])
    def test_base_structured_text_and_idempotent_plan(self):
        from sync_base import text_cell, plan_sync
        self.assertEqual(text_cell([{'text':'B012'}, {'text':'345678'}]), 'B012345678')
        row={'ASIN':'B012345678','自定义SKU':'A','国家':'US','统计时间':'2026-08','采购单价':1}
        creates, updates = plan_sync([row], [('rec1',dict(row)), ('empty', {'文本':None})])
        self.assertEqual(creates, [])
        self.assertEqual(updates, [('rec1',row)])
    def test_base_partial_foreign_record_has_no_managed_key(self):
        from sync_base import existing_key
        self.assertIsNone(existing_key({'ASIN':'B012345678'}))

if __name__ == '__main__': unittest.main()
