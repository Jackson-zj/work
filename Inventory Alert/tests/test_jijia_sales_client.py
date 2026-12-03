import hashlib
import json
from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import httpx
import pytest


def settings():
    return SimpleNamespace(
        jijia_base_url="https://open.gerpgo.com",
        jijia_app_id="app-id",
        jijia_app_key="app-key",
        jijia_asin_batch_size=20,
        jijia_page_size=100,
        jijia_min_request_interval_seconds=5.0,
        timezone="Asia/Shanghai",
    )


def test_sends_asin_list_with_exact_compact_body_signature_and_maps_countries():
    from app.jijia_sales_client import JijiaSalesClient

    requests = []

    def handler(request):
        requests.append(request)
        if request.url.path.endswith("/api_token"):
            return httpx.Response(
                200,
                json={
                    "code": 200,
                    "data": {"accessToken": "token-1"},
                },
            )
        return httpx.Response(
            200,
            json={
                "code": 200,
                "data": {
                    "list": [
                        {
                            "asin": "B001",
                            "countryName": "UK",
                            "unitsOrdered": 3,
                        },
                        {
                            "asin": "B001",
                            "countryName": "DE",
                            "unitsOrdered": 4,
                        },
                        {
                            "asin": "B001",
                            "countryName": "FR",
                            "unitsOrdered": 5,
                        },
                        {
                            "asin": "B001",
                            "countryName": "US",
                            "unitsOrdered": 99,
                        },
                    ],
                    "total": 4,
                },
            },
        )

    result = JijiaSalesClient(
        settings(),
        transport=httpx.MockTransport(handler),
        monotonic=lambda: 0.0,
        sleep=lambda _: None,
    ).get_current_month_sales(
        [" b001 ", "B001"],
        datetime(
            2026, 7, 30, 9, tzinfo=ZoneInfo("Asia/Shanghai")
        ),
    )

    assert result.de == {"B001": Decimal("9")}
    assert result.uk == {"B001": Decimal("3")}
    raw = requests[1].content.decode("utf-8")
    assert "\n" not in raw
    assert json.loads(raw)["asinList"] == ["B001"]
    assert json.loads(raw)["beginDate"] == "2026-07-01"
    assert json.loads(raw)["endDate"] == "2026-07-30"
    assert requests[1].headers["accesstoken"] == "token-1"
    assert requests[1].headers["sign"] == hashlib.md5(
        (raw + "app-key").encode("utf-8")
    ).hexdigest()


def test_waits_five_seconds_after_each_business_response():
    from app.jijia_sales_client import JijiaSalesClient

    now = [100.0]
    sleeps = []
    business_calls = 0

    def monotonic():
        return now[0]

    def sleep(seconds):
        sleeps.append(seconds)
        now[0] += seconds

    def handler(request):
        nonlocal business_calls
        if request.url.path.endswith("/api_token"):
            return httpx.Response(
                200,
                json={"data": {"accessToken": "token-1"}},
            )
        business_calls += 1
        now[0] += 1
        return httpx.Response(
            200,
            json={"data": {"list": [], "total": 0}},
        )

    client_settings = settings()
    client_settings.jijia_asin_batch_size = 1
    JijiaSalesClient(
        client_settings,
        transport=httpx.MockTransport(handler),
        monotonic=monotonic,
        sleep=sleep,
    ).get_current_month_sales(
        ["B001", "B002", "B003"],
        datetime(
            2026, 7, 30, 9, tzinfo=ZoneInfo("Asia/Shanghai")
        ),
    )

    assert business_calls == 3
    assert sleeps == [5.0, 5.0]


def test_sales_transport_error_uses_common_retry_then_succeeds():
    from app.jijia_sales_client import JijiaSalesClient

    sales_calls = 0

    def handler(request):
        nonlocal sales_calls
        if request.url.path.endswith("/api_token"):
            return httpx.Response(
                200, json={"data": {"accessToken": "token-1"}}
            )
        sales_calls += 1
        if sales_calls == 1:
            raise httpx.ReadTimeout("timed out", request=request)
        return httpx.Response(
            200, json={"data": {"list": [], "total": 0}}
        )

    result = JijiaSalesClient(
        settings(),
        transport=httpx.MockTransport(handler),
        monotonic=lambda: 0.0,
        sleep=lambda _seconds: None,
        retry_sleep=lambda _seconds: None,
    ).get_current_month_sales(
        ["B001"],
        datetime(2026, 7, 30, 9, tzinfo=ZoneInfo("Asia/Shanghai")),
    )

    assert result.de == {"B001": Decimal("0")}
    assert sales_calls == 2


def test_http_400_reports_safe_business_context_without_retry(caplog):
    from app.jijia_sales_client import JijiaSalesApiError, JijiaSalesClient

    sales_calls = 0

    def handler(request):
        nonlocal sales_calls
        if request.url.path.endswith("/api_token"):
            return httpx.Response(
                200, json={"data": {"accessToken": "token-1"}}
            )
        sales_calls += 1
        return httpx.Response(400, json={
            "code": 40017,
            "message": "参数错误 ASIN=B001 appKey=top-secret",
        })

    with caplog.at_level(
        "ERROR", logger="inventory_alert.jijia_sales"
    ):
        with pytest.raises(JijiaSalesApiError) as error:
            JijiaSalesClient(
                settings(),
                transport=httpx.MockTransport(handler),
                monotonic=lambda: 0.0,
                sleep=lambda _seconds: None,
                retry_sleep=lambda _seconds: None,
            ).get_current_month_sales(
                ["B001"],
                datetime(
                    2026,
                    7,
                    30,
                    9,
                    tzinfo=ZoneInfo("Asia/Shanghai"),
                ),
            )

    combined = f"{error.value}\n{caplog.text}"
    assert "HTTP 400" in combined
    assert "code=40017" in combined
    assert "参数错误" in combined
    assert "B001" not in combined
    assert "top-secret" not in combined
    assert "appKey" not in combined
    assert sales_calls == 1


def test_token_http_error_reports_safe_response_context():
    from app.jijia_sales_client import JijiaSalesApiError, JijiaSalesClient

    transport = httpx.MockTransport(lambda request: httpx.Response(
        400,
        json={"code": 45001, "message": "鉴权错误 appKey=hidden"},
    ))

    with pytest.raises(JijiaSalesApiError) as error:
        JijiaSalesClient(
            settings(),
            transport=transport,
            monotonic=lambda: 0.0,
            sleep=lambda _seconds: None,
            retry_sleep=lambda _seconds: None,
        ).get_current_month_sales(
            ["B001"],
            datetime(2026, 7, 30, 9, tzinfo=ZoneInfo("Asia/Shanghai")),
        )

    text = str(error.value)
    assert "HTTP 400" in text
    assert "code=45001" in text
    assert "鉴权错误" in text
    assert "hidden" not in text


def test_token_business_error_reports_safe_response_context():
    from app.jijia_sales_client import JijiaSalesApiError, JijiaSalesClient

    transport = httpx.MockTransport(lambda request: httpx.Response(
        200,
        json={
            "code": 45002,
            "message": "鉴权错误 appKey=hidden",
            "data": {},
        },
    ))

    with pytest.raises(JijiaSalesApiError) as error:
        JijiaSalesClient(
            settings(),
            transport=transport,
            monotonic=lambda: 0.0,
            sleep=lambda _seconds: None,
            retry_sleep=lambda _seconds: None,
        ).get_current_month_sales(
            ["B001"],
            datetime(2026, 7, 30, 9, tzinfo=ZoneInfo("Asia/Shanghai")),
        )

    text = str(error.value)
    assert "HTTP 200" in text
    assert "code=45002" in text
    assert "鉴权错误" in text
    assert "hidden" not in text
