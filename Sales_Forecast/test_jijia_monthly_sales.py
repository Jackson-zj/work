import hashlib
import json
import unittest

from jijia_monthly_sales import JijiaMonthlySalesClient, normalize_page


class FakeResponse:
    def __init__(self, payload, status=200):
        self.payload = payload
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def read(self):
        return json.dumps(self.payload).encode()


class JijiaMonthlySalesClientTest(unittest.TestCase):
    def test_uses_compact_signed_body_and_access_token(self):
        requests = []

        def open_url(request, timeout):
            requests.append(request)
            if request.full_url.endswith('/api_token'):
                return FakeResponse({'code': 200, 'data': {'accessToken': 'token-1'}})
            return FakeResponse({'code': 200, 'data': {'list': [], 'total': 0}})

        client = JijiaMonthlySalesClient(
            'https://open.gerpgo.com', 'app-id', 'app-key',
            open_url=open_url, monotonic=lambda: 0, sleep=lambda _: None,
        )
        page = client.fetch(['B001'], '2026-08-01', '2026-08-31', 2)

        self.assertEqual(page, {'list': [], 'total': 0})
        body = requests[1].data.decode()
        self.assertNotIn('\n', body)
        self.assertEqual(json.loads(body), {
            'page': 2, 'pagesize': 100, 'showCurrencyType': 'USD',
            'isShowTotal': False, 'groupByType': 'asin',
            'beginDate': '2026-08-01', 'endDate': '2026-08-31',
            'asinList': ['B001'],
        })
        self.assertEqual(requests[1].headers['Accesstoken'], 'token-1')
        self.assertEqual(
            requests[1].headers['Sign'],
            hashlib.md5((body + 'app-key').encode()).hexdigest(),
        )

    def test_normalizes_sales_rows_and_gb_as_uk(self):
        rows, total = normalize_page({'list': [
            {'asin': 'B001', 'sku': 'SKU1', 'countryName': 'GB', 'unitsOrdered': 3},
            {'asin': 'B001', 'sku': 'SKU1', 'countryName': 'FR', 'unitsOrdered': 4},
            {'asin': 'B002', 'sku': 'SKU2', 'countryName': 'US', 'unitsOrdered': 5},
        ], 'total': 3}, {'B001', 'B002'})

        self.assertEqual(total, 3)
        self.assertEqual(rows, [
            {'asin': 'B001', 'clientSku': 'SKU1', 'country': 'GB', 'site': 'UK', 'salesNum': 3},
            {'asin': 'B001', 'clientSku': 'SKU1', 'country': 'FR', 'site': 'DE', 'salesNum': 4},
            {'asin': 'B002', 'clientSku': 'SKU2', 'country': 'US', 'site': 'US', 'salesNum': 5},
        ])


if __name__ == '__main__':
    unittest.main()
