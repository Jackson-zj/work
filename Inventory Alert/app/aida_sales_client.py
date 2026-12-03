from __future__ import annotations

from collections.abc import Callable, Collection, Iterator
from datetime import datetime
from decimal import Decimal
import time
from zoneinfo import ZoneInfo

import httpx

from app.config import Settings
from app.http_retry import (
    RetryExhausted,
    RetryPolicy,
    execute_with_retry,
    root_http_error,
    safe_http_error_context,
    safe_http_response_context,
)
from app.normalizer import NormalizationError, normalize_asin, normalize_decimal


class AidaSalesApiError(RuntimeError):
    pass


def _is_transient_business_response(response: httpx.Response) -> bool:
    try:
        payload = response.json()
    except (ValueError, TypeError):
        return False
    if not isinstance(payload, dict):
        return False
    message = payload.get("message", payload.get("msg", ""))
    return isinstance(message, str) and (
        "服务器繁忙" in message or "请稍后重试" in message
    )


class AidaSalesClient:
    SALES_PATH = "/instant/sales/list"

    def __init__(
        self,
        settings: Settings,
        transport: httpx.BaseTransport | None = None,
        retry_sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.settings = settings
        self._client = httpx.Client(
            base_url=settings.aida_sales_base_url,
            transport=transport,
            timeout=30,
        )
        self._retry_sleep = retry_sleep

    def get_current_month_sales(
        self,
        asins: Collection[str],
        now: datetime,
    ) -> dict[str, Decimal]:
        local_now = now.astimezone(ZoneInfo(self.settings.timezone))
        start = local_now.replace(
            day=1, hour=0, minute=0, second=0, microsecond=0
        )
        end = local_now.replace(
            hour=23, minute=59, second=59, microsecond=0
        )
        normalized_asins = sorted({
            normalized
            for value in asins
            if (normalized := normalize_asin(value))
        })
        result = {
            asin: Decimal("0")
            for asin in normalized_asins
        }
        for batch in self._batches(
            normalized_asins,
            self.settings.aida_sales_batch_size,
        ):
            self._load_batch_sales(batch, start, end, result)
        return result

    def _load_batch_sales(
        self,
        batch: list[str],
        start: datetime,
        end: datetime,
        result: dict[str, Decimal],
    ) -> None:
        try:
            self._load_batch_sales_unchecked(
                batch, start, end, result
            )
        except AidaSalesApiError:
            raise
        except (
            IndexError,
            KeyError,
            TypeError,
            ValueError,
            NormalizationError,
        ):
            raise AidaSalesApiError(
                "AIDA sales batch response was invalid"
            ) from None

    def _load_batch_sales_unchecked(
        self,
        batch: list[str],
        start: datetime,
        end: datetime,
        result: dict[str, Decimal],
    ) -> None:
        requested = set(batch)
        seen: set[str] = set()
        current = 1
        while True:
            page = self._request_batch_page(batch, start, end, current)
            rows = page["list"]
            if not isinstance(rows, list):
                raise AidaSalesApiError(
                    "AIDA sales response list was invalid"
                )
            if not rows:
                return
            for row in rows:
                if row["index"] is None:
                    continue
                asin = normalize_asin(row["asin"][0]["asin"])
                if asin not in requested:
                    continue
                if asin in seen:
                    raise AidaSalesApiError(
                        f"AIDA sales response contained duplicate ASIN {asin}"
                    )
                result[asin] = normalize_decimal(
                    row["saleNum"]["saleNum"]
                )
                seen.add(asin)
            pagination = page["pagination"]
            response_current = pagination["current"]
            page_size = pagination["pageSize"]
            total = pagination["total"]
            if (
                type(response_current) is not int
                or type(page_size) is not int
                or type(total) is not int
                or response_current != current
                or page_size <= 0
                or total < 0
            ):
                raise AidaSalesApiError(
                    "AIDA sales response pagination was invalid: "
                    f"current={response_current!r} "
                    f"({type(response_current).__name__}), "
                    f"pageSize={page_size!r} "
                    f"({type(page_size).__name__}), "
                    f"total={total!r} ({type(total).__name__}), "
                    f"expected_current={current}, "
                    "requested_pageSize="
                    f"{self.settings.aida_sales_batch_size}"
                )
            if response_current * page_size >= total:
                return
            current += 1

    def _request_batch_page(
        self,
        batch: list[str],
        start: datetime,
        end: datetime,
        current: int,
    ) -> dict:
        body = {
            "language": "zh_CN",
            "input": {
                "customerId": self.settings.saihe_customer_id,
                "batchQuery": "asin",
                "batchSearchWord": batch,
                "start": start.strftime("%Y-%m-%d %H:%M:%S"),
                "end": end.strftime("%Y-%m-%d %H:%M:%S"),
                "currency": "usd",
                "groupby": "asin",
                "listingStatus": "-1",
                "orderby": "saleAmount desc",
                "tab": "saleNum",
                "userId": self.settings.aida_sales_user_id,
            },
            "current": current,
            "pageSize": self.settings.aida_sales_batch_size,
        }
        try:
            response = execute_with_retry(
                lambda: self._post_sales(body),
                policy=RetryPolicy(idempotent=True),
                service="aida",
                operation_name="sales",
                safe_context={
                    "batch_size": len(batch),
                    "page": current,
                },
                retry_if_result=_is_transient_business_response,
                sleep=self._retry_sleep,
            )
            payload = response.json()
            try:
                page = payload["data"]["data"]
            except (KeyError, TypeError):
                context = safe_http_response_context(response)
                raise AidaSalesApiError(
                    "AIDA sales response page was invalid "
                    f"({context})"
                ) from None
            if not isinstance(page, dict):
                raise AidaSalesApiError(
                    "AIDA sales response page was invalid"
                )
            return page
        except AidaSalesApiError:
            raise
        except (
            httpx.HTTPError,
            RetryExhausted,
            ValueError,
            KeyError,
            TypeError,
            NormalizationError,
        ) as exc:
            cause = root_http_error(exc)
            context = safe_http_error_context(cause)
            raise AidaSalesApiError(
                f"AIDA sales batch request failed: {type(cause).__name__} "
                f"({context + ', ' if context else ''}"
                f"batch_size={len(batch)}, page={current})"
            ) from exc

    def _post_sales(self, body: dict) -> httpx.Response:
        response = self._client.post(
            self.SALES_PATH,
            json=body,
            headers={
                "Authorization": (
                    f"Bearer {self.settings.aida_sales_token}"
                )
            },
        )
        response.raise_for_status()
        return response

    @staticmethod
    def _batches(
        values: list[str],
        size: int,
    ) -> Iterator[list[str]]:
        for index in range(0, len(values), size):
            yield values[index:index + size]
