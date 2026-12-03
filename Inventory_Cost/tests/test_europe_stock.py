import unittest
from europe_stock import shop_identity,deduplicate_europe


def row(shop,country='DE',available=860,purchasing=1,delivering=5,price=15):
    return {'店铺':shop,'国家':country,'ASIN':'B0CBPJPTQK','自定义SKU':'JW000279','统计时间':'2026-11','采购单价':price,
        '可用库存数量':available,'FBA采购中数量':purchasing,'运输途中数量':delivering,'在途数量':purchasing+delivering,
        '_listing_missing':False,'_source_row':2,'产品名称':'产品'}


class EuropeStockTests(unittest.TestCase):
    def test_identity_removes_country_but_preserves_operator(self):
        self.assertEqual(shop_identity('AZ-QianYuan-FR'),'AZ-QIANYUAN')
        self.assertEqual(shop_identity('AZ-VM-DE Shenfu'),shop_identity('AZ-VM-IT Shenfu'))
        self.assertNotEqual(shop_identity('AZ-VM-DE Shenfu'),shop_identity('AZ-VM-DE Other'))
        self.assertEqual(shop_identity('AZ-Bas EU-ES Ruiqing'),'AZ-BAS-EU-RUIQING')
        self.assertEqual(shop_identity('AZ-基西欧洲-DE'),shop_identity('AZ-基西荷兰-NL'))
        self.assertEqual(shop_identity('AZ-基西西班牙-ES'),shop_identity('AZ-基西欧洲-DE'))

    def test_field_maxima_distinct_shops_and_uk_are_separate(self):
        rows=[row('AZ-QianYuan-DE'),row('AZ-QianYuan-IT','IT',334,2,0),row('AZ-Other-FR','FR',100,0,0),row('AZ-QianYuan-UK','UK',240,0,0)]
        result,audit=deduplicate_europe(rows)
        self.assertEqual(len(result),3)
        shared=next(r for r in result if r.get('_europe_shop')=='AZ-QIANYUAN')
        self.assertEqual(shared['可用库存数量'],860)
        self.assertEqual(shared['FBA采购中数量'],2)
        self.assertEqual(shared['运输途中数量'],5)
        self.assertEqual(shared['在途数量'],7)
        self.assertEqual(next(r for r in result if r['国家']=='UK')['可用库存数量'],240)
        self.assertEqual(next(g for g in audit['groups'] if g['欧洲店铺主体']=='AZ-QIANYUAN')['站点数'],2)
        self.assertEqual(rows[0]['在途数量'],6)

    def test_missing_is_not_silently_maximized_and_price_conflict_rejected(self):
        missing=row('AZ-QianYuan-FR','FR')|{'_listing_missing':True,'可用库存数量':None,'FBA采购中数量':None,'运输途中数量':None,'在途数量':None}
        result,_=deduplicate_europe([row('AZ-QianYuan-DE'),missing])
        self.assertIsNone(result[0]['可用库存数量'])
        self.assertTrue(result[0]['_listing_missing'])
        with self.assertRaises(ValueError):deduplicate_europe([row('AZ-QianYuan-DE'),row('AZ-QianYuan-FR','FR',price=20)])
