import json
from dataclasses import replace
from decimal import Decimal

import httpx

from app.config import Settings
from app.models import ProductKey


def settings():
    return Settings(
        "https://erpopenplatform.irobotbox.com", 1536, "id", "secret",
        "https://example.test/feishu",
    )


def listing_payload(record_count=1):
    return {"status": "success", "data": {"recordCount": record_count, "amazonBaseInfomationList": [{
        "listingID": 7, "orderSourceID": 9, "orderSourceName": "Amazon-US",
        "asin": "B0192VWSSY", "clientSKU": "WD0000008",
        "availableInventory": 100, "delivering": 40, "purchasing": 10,
    }]}}


def test_auth_and_listing_request():
    from app.saihe_client import SaiheClient

    requests = []
    def handler(request):
        requests.append(request)
        if request.url.path.endswith("GetToken"):
            return httpx.Response(200, json={"status": "success", "token": "token-1"})
        return httpx.Response(200, json=listing_payload())

    rows = SaiheClient(settings(), transport=httpx.MockTransport(handler)).get_listing_stock(["B0192VWSSY"])

    assert rows[0].key == ProductKey("B0192VWSSY", "WD0000008")
    assert rows[0].available_inventory == Decimal("100")
    body = json.loads(requests[1].content)
    assert body["input"]["asins"] == ["B0192VWSSY"]
    assert body["input"]["skus"] == []
    assert body["input"]["orderSourceSKUs"] == []
    assert body["input"]["status"] == 0
    assert body["input"]["onSelfStartTime"] == ""
    assert body["input"]["onSelfEndTime"] == ""
    assert body["input"]["updateStartTime"] == ""
    assert body["input"]["updateEndTime"] == ""
    assert requests[1].headers["authorization"] == "Bearer token-1"


def test_unauthorized_refreshes_token_once():
    from app.saihe_client import SaiheClient

    tokens = iter(["old", "new"])
    listing_calls = 0
    def handler(request):
        nonlocal listing_calls
        if request.url.path.endswith("GetToken"):
            return httpx.Response(200, json={"status": "success", "token": next(tokens)})
        listing_calls += 1
        if listing_calls == 1:
            return httpx.Response(401, json={"status": "unauthorized", "message": "expired"})
        return httpx.Response(200, json=listing_payload())

    rows = SaiheClient(settings(), transport=httpx.MockTransport(handler)).get_listing_stock(["B0192VWSSY"])

    assert len(rows) == 1
    assert listing_calls == 2


def test_pascal_case_listing_response_is_parsed():
    from app.saihe_client import SaiheClient

    payload = {"status": "success", "data": {"RecordCount": 1, "AmazonBaseInfomationList": [{
        "ListingID": 7, "OrderSourceID": 9, "OrderSourceName": "Amazon-US",
        "ASIN": "B0192VWSSY", "ClientSKU": "WD0000008",
        "AvailableInventory": 100, "Delivering": 40, "Purchasing": 10,
    }]}}

    def handler(request):
        if request.url.path.endswith("GetToken"):
            return httpx.Response(200, json={"status": "success", "token": "token-1"})
        return httpx.Response(200, json=payload)

    rows = SaiheClient(settings(), transport=httpx.MockTransport(handler)).get_listing_stock(["B0192VWSSY"])

    assert len(rows) == 1
    assert rows[0].key == ProductKey("B0192VWSSY", "WD0000008")
    assert rows[0].available_inventory == Decimal("100")


def test_api_error_does_not_echo_upstream_message():
    from app.saihe_client import SaiheApiError, SaiheClient

    leaked = "clientSecret=must-not-leak"
    def handler(request):
        if request.url.path.endswith("GetToken"):
            return httpx.Response(200, json={"status": "success", "token": "token-1"})
        return httpx.Response(200, json={"status": "error", "message": leaked})

    import pytest
    with pytest.raises(SaiheApiError) as error:
        SaiheClient(settings(), transport=httpx.MockTransport(handler)).get_listing_stock(["B0192VWSSY"])
    assert leaked not in str(error.value)


def test_invalid_inventory_becomes_per_product_issue():
    from app.saihe_client import SaiheClient

    payload = listing_payload()
    payload["data"]["amazonBaseInfomationList"][0]["availableInventory"] = ""
    def handler(request):
        if request.url.path.endswith("GetToken"):
            return httpx.Response(200, json={"status": "success", "token": "token-1"})
        return httpx.Response(200, json=payload)

    client = SaiheClient(settings(), transport=httpx.MockTransport(handler))
    rows = client.get_listing_stock(["B0192VWSSY"])

    assert rows == []
    assert client.data_issues[0].code == "INVALID_INVENTORY"


def test_listing_transport_error_uses_common_retry_then_succeeds():
    from app.saihe_client import SaiheClient

    listing_calls = 0

    def handler(request):
        nonlocal listing_calls
        if request.url.path.endswith("GetToken"):
            return httpx.Response(
                200, json={"status": "success", "token": "token-1"}
            )
        listing_calls += 1
        if listing_calls == 1:
            raise httpx.ReadTimeout("timed out", request=request)
        return httpx.Response(200, json=listing_payload())

    rows = SaiheClient(
        settings(),
        transport=httpx.MockTransport(handler),
        retry_sleep=lambda _seconds: None,
    ).get_listing_stock(["B0192VWSSY"])

    assert len(rows) == 1
    assert listing_calls == 2


def test_token_transport_error_uses_common_retry_then_succeeds():
    from app.saihe_client import SaiheClient

    token_calls = 0

    def handler(request):
        nonlocal token_calls
        if request.url.path.endswith("GetToken"):
            token_calls += 1
            if token_calls == 1:
                raise httpx.ConnectError("down", request=request)
            return httpx.Response(
                200, json={"status": "success", "token": "token-1"}
            )
        return httpx.Response(200, json=listing_payload())

    rows = SaiheClient(
        settings(),
        transport=httpx.MockTransport(handler),
        retry_sleep=lambda _seconds: None,
    ).get_listing_stock(["B0192VWSSY"])

    assert len(rows) == 1
    assert token_calls == 2


def test_listing_http_error_reports_safe_response_context():
    import pytest

    from app.saihe_client import SaiheApiError, SaiheClient

    def handler(request):
        if request.url.path.endswith("GetToken"):
            return httpx.Response(
                200, json={"status": "success", "token": "token-1"}
            )
        return httpx.Response(400, json={
            "code": 41001,
            "message": "参数错误 ASIN=B0192VWSSY secret=hidden",
        })

    with pytest.raises(SaiheApiError) as error:
        SaiheClient(
            settings(), transport=httpx.MockTransport(handler)
        ).get_listing_stock(["B0192VWSSY"])

    text = str(error.value)
    assert "HTTP 400" in text
    assert "code=41001" in text
    assert "参数错误" in text
    assert "B0192VWSSY" not in text
    assert "hidden" not in text


def test_saihe_token_http_error_reports_safe_response_context():
    import pytest

    from app.saihe_client import SaiheApiError, SaiheClient

    transport = httpx.MockTransport(lambda request: httpx.Response(
        400,
        json={"code": 42001, "message": "凭证错误 secret=hidden"},
    ))

    with pytest.raises(SaiheApiError) as error:
        SaiheClient(settings(), transport=transport).get_listing_stock(
            ["B0192VWSSY"]
        )

    text = str(error.value)
    assert "HTTP 400" in text
    assert "code=42001" in text
    assert "凭证错误" in text
    assert "hidden" not in text


def test_listing_business_error_reports_safe_response_context():
    import pytest

    from app.saihe_client import SaiheApiError, SaiheClient

    def handler(request):
        if request.url.path.endswith("GetToken"):
            return httpx.Response(
                200, json={"status": "success", "token": "token-1"}
            )
        return httpx.Response(200, json={
            "status": "error",
            "code": 41002,
            "message": "业务错误 ASIN=B0192VWSSY secret=hidden",
        })

    with pytest.raises(SaiheApiError) as error:
        SaiheClient(
            settings(), transport=httpx.MockTransport(handler)
        ).get_listing_stock(["B0192VWSSY"])

    text = str(error.value)
    assert "HTTP 200" in text
    assert "code=41002" in text
    assert "业务错误" in text
    assert "hidden" not in text


def test_saihe_token_business_error_reports_safe_response_context():
    import pytest

    from app.saihe_client import SaiheApiError, SaiheClient

    transport = httpx.MockTransport(lambda request: httpx.Response(
        200,
        json={
            "status": "error",
            "code": 42002,
            "message": "凭证错误 secret=hidden",
        },
    ))

    with pytest.raises(SaiheApiError) as error:
        SaiheClient(settings(), transport=transport).get_listing_stock(
            ["B0192VWSSY"]
        )

    text = str(error.value)
    assert "HTTP 200" in text
    assert "code=42002" in text
    assert "凭证错误" in text
    assert "hidden" not in text
