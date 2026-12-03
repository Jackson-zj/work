from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from arrival_notification.config import SaiheConfig
from arrival_notification.saihe import SaiheApiError, SaiheClient, SaiheProtocolError


class Response:
    def __init__(self, body): self.body = body; self.status_code = 200
    def raise_for_status(self): pass
    def json(self): return self.body


class Session:
    def __init__(self, bodies): self.bodies = list(bodies); self.calls = []
    def post(self, url, **kwargs):
        self.calls.append(SimpleNamespace(url=url, json=kwargs["json"], headers=kwargs.get("headers") or {}))
        return Response(self.bodies.pop(0))


def page(codes, token):
    return {"status":"success","message":"","data":{"orderInfoList":[{"orderCode":c} for c in codes],"nextToken":token}}


def cfg():
    return SaiheConfig("https://api", "client-id", "client-secret", 1536, "275", 1, 2, 3, 0, 100)


def auth(token="token-1"):
    return {"status":"success", "message":"", "token":token}


def test_order_pagination_uses_next_token():
    session = Session([auth(), page(["A"], 17), page(["B"], 0)])
    rows = SaiheClient(cfg(), session).list_updated(datetime(2026,7,30), datetime(2026,7,30,23,59,59))
    assert [r["orderCode"] for r in rows] == ["A", "B"]
    assert session.calls[2].json["input"]["nextToken"] == 17


def test_repeating_next_token_is_rejected():
    session = Session([auth(), page([], 17), page([], 17)])
    with pytest.raises(SaiheProtocolError, match="nextToken cycle"):
        SaiheClient(cfg(), session).list_updated(datetime.now(), datetime.now())


def test_negative_next_token_ends_pagination():
    session = Session([auth(), page(["A"], -1)])

    rows = SaiheClient(cfg(), session).list_updated(datetime.now(), datetime.now())

    assert [row["orderCode"] for row in rows] == ["A"]
    assert len(session.calls) == 2


def test_authenticates_and_sends_bearer_token():
    session = Session([auth(), page([], 0)])

    SaiheClient(cfg(), session).list_updated(datetime.now(), datetime.now())

    assert session.calls[0].url.endswith("/api/Authorize/Auth/GetToken")
    assert session.calls[0].json == {
        "customerId": 1536,
        "clientId": "client-id",
        "clientSecret": "client-secret",
    }
    assert session.calls[1].headers["Authorization"] == "Bearer token-1"


def test_unauthorized_refreshes_token_and_replays_once():
    unauthorized = {"status":"unauthorized", "message":"expired", "data":None}
    session = Session([auth("token-1"), unauthorized, auth("token-2"), page([], 0)])

    SaiheClient(cfg(), session).list_updated(datetime.now(), datetime.now())

    assert [call.url.endswith("/api/Authorize/Auth/GetToken") for call in session.calls] == [True, False, True, False]
    assert session.calls[3].headers["Authorization"] == "Bearer token-2"


def test_second_unauthorized_is_not_retried():
    unauthorized = {"status":"unauthorized", "message":"expired", "data":None}
    session = Session([auth("token-1"), unauthorized, auth("token-2"), unauthorized])

    with pytest.raises(SaiheApiError, match="expired"):
        SaiheClient(cfg(), session).list_updated(datetime.now(), datetime.now())

    assert len(session.calls) == 4


def test_authentication_error_does_not_expose_secret():
    session = Session([{"status":"error", "message":"bad client-secret"}])

    with pytest.raises(SaiheApiError) as exc_info:
        SaiheClient(cfg(), session).list_updated(datetime.now(), datetime.now())

    assert "client-secret" not in str(exc_info.value)


def test_get_order_accepts_pascal_case_fields_returned_by_api():
    response = {
        "status": "success",
        "message": "",
        "data": {
            "OrderInfoList": [{
                "OrderCode": "20260520112918859516",
                "OrderDescription": "arrival note",
                "ServiceAdminName": "operator",
                "AddTime": "2026-05-20 11:29:57",
                "UpdateTime": "2026-05-22 16:40:12",
                "OrderList": [{"Sku": "SKU-1", "ProductNum": 2}],
            }],
            "nextToken": 0,
        },
    }
    session = Session([auth(), response])

    order = SaiheClient(cfg(), session).get_order("20260520112918859516")

    assert order.order_code == "20260520112918859516"
    assert order.description == "arrival note"
    assert order.operator == "operator"
    assert [(line.sku, line.product_num) for line in order.lines] == [("SKU-1", 2)]


def test_list_updated_normalizes_pascal_case_order_fields():
    response = {
        "status": "success",
        "message": "",
        "data": {
            "OrderInfoList": [{
                "OrderCode": "ORDER-1",
                "AddTime": "2026-08-01 10:00:00",
                "UpdateTime": "2026-08-02 11:00:00",
            }],
            "NextToken": 0,
        },
    }
    session = Session([auth(), response])

    rows = SaiheClient(cfg(), session).list_updated(datetime.now(), datetime.now())

    assert rows == [{
        "orderCode": "ORDER-1",
        "addTime": "2026-08-01 10:00:00",
        "updateTime": "2026-08-02 11:00:00",
    }]


def test_inventory_accepts_pascal_case_response_fields():
    response = {
        "status": "success",
        "message": "",
        "data": {
            "ProductInventoryList": [{"SKU": "SKU-1", "GoodNum": 7}],
            "TotalPages": 1,
        },
    }
    session = Session([auth(), response])

    inventory = SaiheClient(cfg(), session).get_inventory(["SKU-1"])

    assert inventory == {"SKU-1": 7}
