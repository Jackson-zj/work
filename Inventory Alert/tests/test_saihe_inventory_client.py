import json
from decimal import Decimal

import httpx

from app.config import Settings


def settings():
    return Settings(
        "https://erpopenplatform.irobotbox.com",
        1536,
        "id",
        "secret",
        "https://example.test/feishu",
    )


def test_batches_client_skus_and_sums_good_num_across_pages():
    from app.saihe_inventory_client import SaiheInventoryClient

    requests = []

    def handler(request):
        requests.append(request)
        if request.url.path.endswith("GetToken"):
            return httpx.Response(
                200,
                json={"status": "success", "token": "token-1"},
            )
        body = json.loads(request.content)
        page = body["input"]["currentPage"]
        rows = (
            [
                {"clientSKU": "SKU-A", "goodNum": 4},
                {"clientSKU": "SKU-A", "goodNum": 6},
                {"clientSKU": "SKU-B", "goodNum": 3},
            ]
            if page == 1
            else [{"clientSKU": "SKU-B", "goodNum": 2}]
        )
        return httpx.Response(
            200,
            json={
                "status": "success",
                "data": {
                    "totalCount": 4,
                    "currentPage": page,
                    "totalPages": 2,
                    "pageSize": 500,
                    "productInventoryList": rows,
                },
            },
        )

    result = SaiheInventoryClient(
        settings(),
        transport=httpx.MockTransport(handler),
    ).get_inventory([" SKU-B ", "SKU-A", "SKU-A"], "US")

    assert result == {
        "SKU-A": Decimal("10"),
        "SKU-B": Decimal("5"),
    }
    first = json.loads(requests[1].content)["input"]
    assert first["clientSKU"] == "SKU-A,SKU-B"
    assert first["warehouseID"] == "1005,3560"
    assert first["pageSize"] == 500
    assert first["currentPage"] == 1
    assert json.loads(requests[2].content)["input"]["currentPage"] == 2


def test_missing_requested_sku_is_zero_but_unrequested_sku_is_rejected():
    import pytest

    from app.saihe_inventory_client import (
        SaiheInventoryApiError,
        SaiheInventoryClient,
    )

    responses = iter([
        {"status": "success", "token": "token-1"},
        {
            "status": "success",
            "data": {
                "totalCount": 1,
                "currentPage": 1,
                "totalPages": 1,
                "pageSize": 500,
                "productInventoryList": [
                    {"clientSKU": "NOT-REQUESTED", "goodNum": 1}
                ],
            },
        },
    ])

    def handler(request):
        return httpx.Response(200, json=next(responses))

    with pytest.raises(
        SaiheInventoryApiError,
        match="unrequested",
    ):
        SaiheInventoryClient(
            settings(),
            transport=httpx.MockTransport(handler),
        ).get_inventory(["SKU-A"], "US")


def test_accepts_real_api_pascal_case_inventory_fields():
    from app.saihe_inventory_client import SaiheInventoryClient

    responses = iter([
        {"status": "success", "token": "token-1"},
        {
            "status": "success",
            "data": {
                "TotalCount": 1,
                "CurrentPage": 1,
                "TotalPages": 1,
                "PageSize": 500,
                "ProductInventoryList": [
                    {"ClientSKU": "SKU-A", "GoodNum": 7}
                ],
            },
        },
    ])

    def handler(_request):
        return httpx.Response(200, json=next(responses))

    result = SaiheInventoryClient(
        settings(),
        transport=httpx.MockTransport(handler),
    ).get_inventory(["SKU-A"], "DE")

    assert result == {"SKU-A": Decimal("7")}


def test_uses_only_the_warehouses_assigned_to_each_country():
    from app.saihe_inventory_client import SaiheInventoryClient

    expected = {"US": "1005,3560", "DE": "963", "UK": "3567"}
    for country, warehouse_ids in expected.items():
        requests = []

        def handler(request):
            requests.append(request)
            if request.url.path.endswith("GetToken"):
                return httpx.Response(200, json={"status": "success", "token": "token-1"})
            return httpx.Response(200, json={
                "status": "success",
                "data": {
                    "totalCount": 0,
                    "currentPage": 1,
                    "totalPages": 0,
                    "pageSize": 500,
                    "productInventoryList": [],
                },
            })

        SaiheInventoryClient(
            settings(), transport=httpx.MockTransport(handler)
        ).get_inventory(["SKU-A"], country)

        assert json.loads(requests[1].content)["input"]["warehouseID"] == warehouse_ids


def test_retries_inventory_timeout_once_then_returns_inventory():
    from app.saihe_inventory_client import SaiheInventoryClient

    inventory_attempts = 0

    def handler(request):
        nonlocal inventory_attempts
        if request.url.path.endswith("GetToken"):
            return httpx.Response(200, json={"status": "success", "token": "token-1"})
        inventory_attempts += 1
        if inventory_attempts == 1:
            raise httpx.ReadTimeout("timed out", request=request)
        return httpx.Response(200, json={
            "status": "success", "data": {
                "totalCount": 1, "currentPage": 1, "totalPages": 1,
                "pageSize": 500, "productInventoryList": [
                    {"clientSKU": "SKU-A", "goodNum": 7}
                ],
            },
        })

    result = SaiheInventoryClient(
        settings(),
        transport=httpx.MockTransport(handler),
        retry_sleep=lambda _seconds: None,
    ).get_inventory(["SKU-A"], "US")

    assert result == {"SKU-A": Decimal("7")}
    assert inventory_attempts == 2


def test_final_inventory_timeout_reports_safe_request_context():
    import pytest

    from app.saihe_inventory_client import SaiheInventoryApiError, SaiheInventoryClient

    inventory_attempts = 0

    def handler(request):
        nonlocal inventory_attempts
        if request.url.path.endswith("GetToken"):
            return httpx.Response(200, json={"status": "success", "token": "token-1"})
        inventory_attempts += 1
        raise httpx.ReadTimeout("timed out", request=request)

    with pytest.raises(
        SaiheInventoryApiError,
        match=r"ReadTimeout.*batch_size=1.*page=1",
    ):
        SaiheInventoryClient(
            settings(),
            transport=httpx.MockTransport(handler),
            retry_sleep=lambda _seconds: None,
        ).get_inventory(["SKU-A"], "US")

    assert inventory_attempts == 2


def test_inventory_http_error_reports_safe_response_context():
    import pytest

    from app.saihe_inventory_client import (
        SaiheInventoryApiError,
        SaiheInventoryClient,
    )

    def handler(request):
        if request.url.path.endswith("GetToken"):
            return httpx.Response(
                200, json={"status": "success", "token": "token-1"}
            )
        return httpx.Response(400, json={
            "code": 43001,
            "message": "库存参数错误 SKU=SKU-A token=hidden",
        })

    with pytest.raises(SaiheInventoryApiError) as error:
        SaiheInventoryClient(
            settings(), transport=httpx.MockTransport(handler)
        ).get_inventory(["SKU-A"], "US")

    text = str(error.value)
    assert "HTTP 400" in text
    assert "code=43001" in text
    assert "库存参数错误" in text
    assert "SKU-A" not in text
    assert "hidden" not in text


def test_inventory_business_error_reports_safe_response_context():
    import pytest

    from app.saihe_inventory_client import (
        SaiheInventoryApiError,
        SaiheInventoryClient,
    )

    def handler(request):
        if request.url.path.endswith("GetToken"):
            return httpx.Response(
                200, json={"status": "success", "token": "token-1"}
            )
        return httpx.Response(200, json={
            "status": "error",
            "code": 43002,
            "message": "业务错误 SKU=SKU-A secret=hidden",
        })

    with pytest.raises(SaiheInventoryApiError) as error:
        SaiheInventoryClient(
            settings(), transport=httpx.MockTransport(handler)
        ).get_inventory(["SKU-A"], "US")

    text = str(error.value)
    assert "HTTP 200" in text
    assert "code=43002" in text
    assert "业务错误" in text
    assert "hidden" not in text


def test_inventory_token_business_error_reports_safe_response_context():
    import pytest

    from app.saihe_inventory_client import (
        SaiheInventoryApiError,
        SaiheInventoryClient,
    )

    transport = httpx.MockTransport(lambda request: httpx.Response(
        200,
        json={
            "status": "error",
            "code": 43003,
            "message": "凭证错误 secret=hidden",
        },
    ))

    with pytest.raises(SaiheInventoryApiError) as error:
        SaiheInventoryClient(
            settings(), transport=transport
        ).get_inventory(["SKU-A"], "US")

    text = str(error.value)
    assert "HTTP 200" in text
    assert "code=43003" in text
    assert "凭证错误" in text
    assert "hidden" not in text
