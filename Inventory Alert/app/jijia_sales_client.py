from __future__ import annotations

from collections.abc import Callable, Collection, Iterator
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
import hashlib
import json
import logging
import time
from zoneinfo import ZoneInfo

import httpx

from app.normalizer import (
    NormalizationError,
    normalize_asin,
    normalize_decimal,
)
from app.http_retry import (
    RetryExhausted,
    RetryPolicy,
    execute_with_retry,
    root_http_error,
    safe_http_error_context,
    safe_http_response_context,
)


LOGGER = logging.getLogger("inventory_alert.jijia_sales")


class JijiaSalesApiError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class JijiaSalesResult:
    de: dict[str, Decimal]
    uk: dict[str, Decimal]


class JijiaSalesClient:
    TOKEN_PATH = "/api/open/api_token"
    SALES_PATH = (
        "/api/open/operation/sts/"
        "listingAnalyzeMultiIndex/page"
    )

    def __init__(
        self,
        settings,
        transport: httpx.BaseTransport | None = None,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        retry_sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.settings = settings
        self._client = httpx.Client(
            base_url=settings.jijia_base_url,
            transport=transport,
            timeout=30,
        )
        self._monotonic = monotonic
        self._sleep = sleep
        self._retry_sleep = retry_sleep
        self._token: str | None = None
        self._last_request_completed: float | None = None

    def get_current_month_sales(
        self,
        asins: Collection[str],
        now: datetime,
    ) -> JijiaSalesResult:
        normalized = sorted({
            asin
            for value in asins
            if (asin := normalize_asin(value))
        })
        de = {asin: Decimal("0") for asin in normalized}
        uk = {asin: Decimal("0") for asin in normalized}
        local_now = now.astimezone(
            ZoneInfo(self.settings.timezone)
        )
        begin_date = local_now.replace(day=1).date().isoformat()
        end_date = local_now.date().isoformat()
        for batch in self._batches(
            normalized,
            self.settings.jijia_asin_batch_size,
        ):
            self._load_batch(
                batch, begin_date, end_date, de, uk
            )
        return JijiaSalesResult(de=de, uk=uk)

    def _load_batch(
        self,
        batch: list[str],
        begin_date: str,
        end_date: str,
        de: dict[str, Decimal],
        uk: dict[str, Decimal],
    ) -> None:
        requested = set(batch)
        page_number = 1
        while True:
            data = self._request_page(
                batch,
                begin_date,
                end_date,
                page_number,
            )
            try:
                rows = (
                    data.get("list")
                    or data.get("rows")
                    or data.get("records")
                    or []
                )
                if not isinstance(rows, list):
                    raise ValueError
                for row in rows:
                    asin = normalize_asin(row["asin"])
                    country = str(
                        row["countryName"]
                    ).strip().upper()
                    units = normalize_decimal(
                        row["unitsOrdered"]
                    )
                    if asin not in requested:
                        raise JijiaSalesApiError(
                            "Jijia response contained "
                            "unrequested ASIN"
                        )
                    if not country:
                        raise ValueError
                    if country == "UK":
                        uk[asin] += units
                    elif country != "US":
                        de[asin] += units
                total = int(
                    data.get("total")
                    or data.get("totalCount")
                    or len(rows)
                )
                if (
                    total < 0
                    or page_number
                    * self.settings.jijia_page_size
                    >= total
                    or not rows
                ):
                    return
                page_number += 1
            except JijiaSalesApiError:
                raise
            except (
                KeyError,
                TypeError,
                ValueError,
                NormalizationError,
            ):
                raise JijiaSalesApiError(
                    "Jijia sales response was invalid"
                ) from None

    def _request_page(
        self,
        batch: list[str],
        begin_date: str,
        end_date: str,
        page_number: int,
    ) -> dict:
        body = {
            "page": page_number,
            "pagesize": self.settings.jijia_page_size,
            "showCurrencyType": "USD",
            "isShowTotal": False,
            "groupByType": "asin",
            "beginDate": begin_date,
            "endDate": end_date,
            "asinList": batch,
        }
        raw_body = json.dumps(
            body,
            ensure_ascii=False,
            separators=(",", ":"),
        )
        sign = hashlib.md5(
            (
                raw_body + self.settings.jijia_app_key
            ).encode("utf-8")
        ).hexdigest().lower()
        for _ in range(2):
            try:
                response = execute_with_retry(
                    lambda: self._post_sales(raw_body, sign),
                    policy=RetryPolicy(idempotent=True),
                    service="jijia",
                    operation_name="sales",
                    safe_context={
                        "batch_size": len(batch),
                        "page": page_number,
                    },
                    sleep=self._retry_sleep,
                )
                if response.status_code == 401:
                    self._token = None
                    continue
                response.raise_for_status()
                payload = response.json()
                if self._is_unauthorized(payload):
                    self._token = None
                    continue
                data = payload.get("data")
                if not isinstance(data, dict):
                    raise ValueError
                return data
            except (
                httpx.HTTPError,
                RetryExhausted,
                ValueError,
                TypeError,
            ) as exc:
                cause = root_http_error(exc)
                http_context = safe_http_error_context(cause)
                if http_context:
                    LOGGER.error(
                        "Jijia sales HTTP request rejected: %s "
                        "batch_size=%d page=%d",
                        http_context,
                        len(batch),
                        page_number,
                    )
                raise JijiaSalesApiError(
                    f"Jijia sales request failed: {type(cause).__name__} "
                    f"({http_context + ', ' if http_context else ''}"
                    f"batch_size={len(batch)}, page={page_number})"
                ) from exc
        raise JijiaSalesApiError(
            "Jijia sales API unauthorized after token refresh"
        )

    def _post_sales(
        self, raw_body: str, sign: str
    ) -> httpx.Response:
        self._wait_for_rate_limit()
        response = self._client.post(
            self.SALES_PATH,
            content=raw_body.encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "accessToken": self._get_token(),
                "sign": sign,
            },
        )
        self._last_request_completed = self._monotonic()
        if response.status_code != 401:
            response.raise_for_status()
        return response

    def _wait_for_rate_limit(self) -> None:
        now = self._monotonic()
        if self._last_request_completed is not None:
            remaining = (
                self.settings.jijia_min_request_interval_seconds
                - (now - self._last_request_completed)
            )
            if remaining > 0:
                self._sleep(remaining)

    def _get_token(self) -> str:
        if self._token:
            return self._token
        try:
            response = execute_with_retry(
                self._post_token,
                policy=RetryPolicy(idempotent=True),
                service="jijia",
                operation_name="token",
                sleep=self._retry_sleep,
            )
            payload = response.json()
            data = payload.get("data") or {}
            token = str(
                data.get("accessToken")
                or data.get("token")
                or payload.get("accessToken")
                or ""
            ).strip()
            if not token:
                context = safe_http_response_context(response)
                raise JijiaSalesApiError(
                    f"Jijia authentication was rejected ({context})"
                )
            self._token = token
            return token
        except (
            httpx.HTTPError,
            RetryExhausted,
            ValueError,
            TypeError,
        ) as exc:
            cause = root_http_error(exc)
            context = safe_http_error_context(cause)
            raise JijiaSalesApiError(
                f"Jijia authentication failed: {type(cause).__name__}"
                f" ({context})" if context else
                f"Jijia authentication failed: {type(cause).__name__}"
            ) from exc

    def _post_token(self) -> httpx.Response:
        response = self._client.post(
            self.TOKEN_PATH,
            json={
                "appId": self.settings.jijia_app_id,
                "appKey": self.settings.jijia_app_key,
            },
        )
        response.raise_for_status()
        return response

    @staticmethod
    def _is_unauthorized(payload: dict) -> bool:
        return (
            str(payload.get("status", "")).lower()
            == "unauthorized"
            or payload.get("code") in {401, "401"}
        )

    @staticmethod
    def _batches(
        values: list[str], size: int
    ) -> Iterator[list[str]]:
        for index in range(0, len(values), size):
            yield values[index:index + size]
