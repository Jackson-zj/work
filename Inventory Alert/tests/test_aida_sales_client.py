import json
from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

import httpx
import pytest

from app.config import Settings


NOW = datetime(2026, 7, 27, 9, 0, tzinfo=ZoneInfo("Asia/Shanghai"))


def settings(batch_size: int = 200) -> Settings:
    return Settings(
        "https://erpopenplatform.irobotbox.com",
        1536,
        "id",
        "secret",
        "https://example.test/feishu",
        aida_sales_base_url="https://aida-new.irobotbox.com",
        aida_sales_token="sales-token",
        aida_sales_user_id=1124,
        aida_sales_batch_size=batch_size,
    )


def row(asin: str, sale_num: object, index: int = 1) -> dict:
    return {
        "index": index,
        "asin": [{"asin": asin}],
        "saleNum": {"saleNum": sale_num, "evSaleNum": 0},
    }


def payload(
    rows: list[dict],
    *,
    current: int = 1,
    page_size: int = 200,
    total: int | None = None,
) -> dict:
    return {
        "data": {
            "dot": 0,
            "columns": [],
            "data": {
                "list": rows,
                "pagination": {
                    "current": current,
                    "pageSize": page_size,
                    "total": len(rows) if total is None else total,
                },
            },
        }
    }


def test_batches_normalized_asins_and_matches_sales_by_returned_asin():
    from app.aida_sales_client import AidaSalesClient

    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            json=payload([
                {"index": None, "asin": None, "saleNum": None},
                row("UNREQUESTED", 99, 2),
                row("B001", 12, 3),
            ]),
        )

    result = AidaSalesClient(
        settings(), transport=httpx.MockTransport(handler)
    ).get_current_month_sales([" b002 ", "b001", "B001"], NOW)

    assert result == {"B001": Decimal("12"), "B002": Decimal("0")}
    assert len(requests) == 1
    assert requests[0].url.path == "/instant/sales/list"
    assert requests[0].headers["authorization"] == "Bearer sales-token"
    body = json.loads(requests[0].content)
    assert body == {
        "language": "zh_CN",
        "input": {
            "customerId": 1536,
            "batchQuery": "asin",
            "batchSearchWord": ["B001", "B002"],
            "start": "2026-07-01 00:00:00",
            "end": "2026-07-27 23:59:59",
            "currency": "usd",
            "groupby": "asin",
            "listingStatus": "-1",
            "orderby": "saleAmount desc",
            "tab": "saleNum",
            "userId": 1124,
        },
        "current": 1,
        "pageSize": 200,
    }


def test_splits_batches_and_reads_all_pages():
    from app.aida_sales_client import AidaSalesClient

    request_inputs: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        request_body = json.loads(request.content)
        request_inputs.append(request_body)
        batch = request_body["input"]["batchSearchWord"]
        current = request_body["current"]
        if batch == ["B001", "B002"] and current == 1:
            return httpx.Response(
                200, json=payload([row("B001", 1)], page_size=2, total=3)
            )
        if batch == ["B001", "B002"] and current == 2:
            return httpx.Response(
                200,
                json=payload(
                    [row("B002", 2)],
                    current=2,
                    page_size=2,
                    total=3,
                ),
            )
        return httpx.Response(
            200, json=payload([row("B003", 3)], page_size=2)
        )

    result = AidaSalesClient(
        settings(batch_size=2), transport=httpx.MockTransport(handler)
    ).get_current_month_sales(["B003", "B001", "B002"], NOW)

    assert result == {
        "B001": Decimal("1"),
        "B002": Decimal("2"),
        "B003": Decimal("3"),
    }
    assert [
        (
            value["input"]["batchSearchWord"],
            value["current"],
            value["pageSize"],
        )
        for value in request_inputs
    ] == [
        (["B001", "B002"], 1, 2),
        (["B001", "B002"], 2, 2),
        (["B003"], 1, 2),
    ]


def test_uses_server_capped_page_size_for_pagination():
    from app.aida_sales_client import AidaSalesClient

    requested_pages: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        current = json.loads(request.content)["current"]
        requested_pages.append(current)
        response_row = (
            row("B001", 7)
            if current == 14
            else row(f"UNREQUESTED-{current}", 99)
        )
        return httpx.Response(
            200,
            json=payload(
                [response_row],
                current=current,
                page_size=10,
                total=134,
            ),
        )

    result = AidaSalesClient(
        settings(), transport=httpx.MockTransport(handler)
    ).get_current_month_sales(["B001"], NOW)

    assert requested_pages == list(range(1, 15))
    assert result == {"B001": Decimal("7")}


def test_empty_result_means_zero_current_month_sales():
    from app.aida_sales_client import AidaSalesClient

    transport = httpx.MockTransport(
        lambda request: httpx.Response(
            200,
            json={"data": {"data": {"list": []}}},
        )
    )

    result = AidaSalesClient(
        settings(), transport=transport
    ).get_current_month_sales(["B08ZHYJPSD"], NOW)

    assert result == {"B08ZHYJPSD": Decimal("0")}


def test_duplicate_matching_asin_across_pages_is_rejected():
    from app.aida_sales_client import AidaSalesApiError, AidaSalesClient

    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            200,
            json=payload(
                [row("B001", calls)],
                current=calls,
                page_size=1,
                total=2,
            ),
        )

    with pytest.raises(AidaSalesApiError, match="duplicate"):
        AidaSalesClient(
            settings(batch_size=1), transport=httpx.MockTransport(handler)
        ).get_current_month_sales(["B001"], NOW)


@pytest.mark.parametrize(
    "response_payload",
    [
        payload([{"index": 1, "asin": [], "saleNum": {"saleNum": 1}}]),
        payload([{"index": 1, "asin": [{"asin": "B001"}], "saleNum": {}}]),
        payload([row("B001", "")]),
        payload([row("B001", -1)]),
        {"data": {"data": {"list": [row("B001", 1)]}}},
        {"data": {"data": {"list": "not-a-list"}}},
    ],
)
def test_rejects_invalid_batch_response(response_payload):
    from app.aida_sales_client import AidaSalesApiError, AidaSalesClient

    transport = httpx.MockTransport(
        lambda request: httpx.Response(200, json=response_payload)
    )

    with pytest.raises(AidaSalesApiError):
        AidaSalesClient(
            settings(), transport=transport
        ).get_current_month_sales(["B001"], NOW)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("current", True),
        ("current", "1"),
        ("pageSize", 200.9),
        ("pageSize", "200"),
        ("pageSize", 0),
        ("pageSize", -1),
        ("total", False),
        ("total", "1"),
    ],
)
def test_rejects_non_integer_or_mismatched_pagination(
    field: str, value: object
) -> None:
    from app.aida_sales_client import AidaSalesApiError, AidaSalesClient

    response_payload = payload([row("B001", 1)])
    response_payload["data"]["data"]["pagination"][field] = value
    transport = httpx.MockTransport(
        lambda request: httpx.Response(200, json=response_payload)
    )

    with pytest.raises(AidaSalesApiError, match="pagination"):
        AidaSalesClient(
            settings(), transport=transport
        ).get_current_month_sales(["B001"], NOW)


def test_invalid_pagination_error_identifies_values_and_types() -> None:
    from app.aida_sales_client import AidaSalesApiError, AidaSalesClient

    response_payload = payload([row("B001", 1)])
    response_payload["data"]["data"]["pagination"] = {
        "current": "1",
        "pageSize": 199,
        "total": 1,
    }
    transport = httpx.MockTransport(
        lambda request: httpx.Response(200, json=response_payload)
    )

    with pytest.raises(AidaSalesApiError) as error:
        AidaSalesClient(
            settings(), transport=transport
        ).get_current_month_sales(["B001"], NOW)

    assert str(error.value) == (
        "AIDA sales response pagination was invalid: "
        "current='1' (str), pageSize=199 (int), total=1 (int), "
        "expected_current=1, requested_pageSize=200"
    )


def test_http_error_does_not_expose_token_or_upstream_body():
    from app.aida_sales_client import AidaSalesApiError, AidaSalesClient

    leaked = "sales-token upstream-secret"
    transport = httpx.MockTransport(
        lambda request: httpx.Response(500, text=leaked)
    )

    with pytest.raises(AidaSalesApiError) as error:
        AidaSalesClient(
            settings(), transport=transport
        ).get_current_month_sales(["B001"], NOW)

    assert "sales-token" not in str(error.value)
    assert "upstream-secret" not in str(error.value)


def test_transport_error_uses_common_retry_then_succeeds():
    from app.aida_sales_client import AidaSalesClient

    calls = 0

    def handler(request):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise httpx.ReadTimeout("timed out", request=request)
        return httpx.Response(200, json=payload([row("B001", 4)]))

    result = AidaSalesClient(
        settings(),
        transport=httpx.MockTransport(handler),
        retry_sleep=lambda _seconds: None,
    ).get_current_month_sales(["B001"], NOW)

    assert result == {"B001": Decimal("4")}
    assert calls == 2


def test_http_error_reports_safe_response_context():
    from app.aida_sales_client import AidaSalesApiError, AidaSalesClient

    transport = httpx.MockTransport(lambda request: httpx.Response(
        400,
        json={"code": 44001, "message": "查询错误 ASIN=B001 token=hidden"},
    ))

    with pytest.raises(AidaSalesApiError) as error:
        AidaSalesClient(settings(), transport=transport).get_current_month_sales(
            ["B001"], NOW
        )

    text = str(error.value)
    assert "HTTP 400" in text
    assert "code=44001" in text
    assert "查询错误" in text
    assert "B001" not in text
    assert "hidden" not in text


def test_business_error_reports_safe_response_context():
    from app.aida_sales_client import AidaSalesApiError, AidaSalesClient

    transport = httpx.MockTransport(lambda request: httpx.Response(
        200,
        json={"code": 44002, "message": "业务错误 ASIN=B001 secret=hidden"},
    ))

    with pytest.raises(AidaSalesApiError) as error:
        AidaSalesClient(settings(), transport=transport).get_current_month_sales(
            ["B001"], NOW
        )

    text = str(error.value)
    assert "HTTP 200" in text
    assert "code=44002" in text
    assert "业务错误" in text
    assert "hidden" not in text


def test_busy_business_response_is_retried_then_succeeds():
    from app.aida_sales_client import AidaSalesClient

    calls = 0
    waits = []

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(
                200,
                json={"message": "服务器繁忙,请稍后重试"},
            )
        return httpx.Response(200, json=payload([row("B001", 6)]))

    result = AidaSalesClient(
        settings(),
        transport=httpx.MockTransport(handler),
        retry_sleep=waits.append,
    ).get_current_month_sales(["B001"], NOW)

    assert result == {"B001": Decimal("6")}
    assert calls == 2
    assert waits == [1.0]


def test_busy_business_response_exhaustion_keeps_safe_error_context():
    from app.aida_sales_client import AidaSalesApiError, AidaSalesClient

    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            200,
            json={"code": 50001, "message": "服务器繁忙,请稍后重试"},
        )

    with pytest.raises(AidaSalesApiError) as error:
        AidaSalesClient(
            settings(),
            transport=httpx.MockTransport(handler),
            retry_sleep=lambda _seconds: None,
        ).get_current_month_sales(["B001"], NOW)

    assert calls == 2
    assert "HTTP 200" in str(error.value)
    assert "code=50001" in str(error.value)
    assert "服务器繁忙,请稍后重试" in str(error.value)


def test_non_transient_business_error_is_not_retried():
    from app.aida_sales_client import AidaSalesApiError, AidaSalesClient

    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            200,
            json={"code": 40001, "message": "查询参数错误"},
        )

    with pytest.raises(AidaSalesApiError, match="查询参数错误"):
        AidaSalesClient(
            settings(),
            transport=httpx.MockTransport(handler),
            retry_sleep=lambda _seconds: None,
        ).get_current_month_sales(["B001"], NOW)

    assert calls == 1
