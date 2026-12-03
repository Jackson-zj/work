from __future__ import annotations

from collections.abc import Callable, Collection, Iterator
import time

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
from app.models import DataIssue, ListingStock, ProductKey
from app.normalizer import NormalizationError, normalize_asin, normalize_client_sku, normalize_decimal


class SaiheApiError(RuntimeError):
    pass


class SaiheClient:
    TOKEN_PATH = "/api/Authorize/Auth/GetToken"
    LISTING_PATH = "/api/Listing/AmazonProductBase/GetAmazonBaseInformationList"

    def __init__(
        self,
        settings: Settings,
        transport: httpx.BaseTransport | None = None,
        retry_sleep: Callable[[float], None] = time.sleep,
    ):
        self.settings = settings
        self._client = httpx.Client(base_url=settings.saihe_base_url, transport=transport, timeout=30)
        self._token: str | None = None
        self._retry_sleep = retry_sleep
        self.data_issues: list[DataIssue] = []

    def get_listing_stock(self, asins: Collection[str]) -> list[ListingStock]:
        self.data_issues = []
        normalized = sorted({normalize_asin(asin) for asin in asins if normalize_asin(asin)})
        result: list[ListingStock] = []
        for batch in self._batches(normalized, 200):
            page_index = 1
            collected = 0
            while True:
                payload = self._listing_page(batch, page_index)
                data = payload.get("data") or {}
                rows = data.get("AmazonBaseInfomationList") or data.get("amazonBaseInfomationList") or []
                for row in rows:
                    key = ProductKey(
                        normalize_asin(row.get("ASIN") or row.get("asin")),
                        normalize_client_sku(row.get("ClientSKU") or row.get("clientSKU")),
                    )
                    try:
                        result.append(ListingStock(
                            key, int(row.get("ListingID") or row.get("listingID") or 0),
                            int(row.get("OrderSourceID") or row.get("orderSourceID") or 0),
                            str(row.get("OrderSourceName") or row.get("orderSourceName") or ""),
                            normalize_decimal(row.get("AvailableInventory", row.get("availableInventory"))),
                            normalize_decimal(row.get("Delivering", row.get("delivering"))),
                            normalize_decimal(row.get("Purchasing", row.get("purchasing"))),
                        ))
                    except (NormalizationError, TypeError, ValueError):
                        self.data_issues.append(DataIssue(
                            "INVALID_INVENTORY", "赛盒库存字段为空、非数字或负数", key,
                            details={"listingID": row.get("ListingID") or row.get("listingID")},
                        ))
                collected += len(rows)
                record_count = int(data.get("RecordCount") or data.get("recordCount") or collected)
                if not rows or collected >= record_count:
                    break
                page_index += 1
        return result

    def _listing_page(self, asins: list[str], page_index: int) -> dict:
        body = {"language": "zh_CN", "input": {
            "customerID": self.settings.saihe_customer_id, "orderSourceID": 0,
            "asins": asins, "skus": [], "orderSourceSKUs": [],
            "status": 0,
            "onSelfStartTime": "", "onSelfEndTime": "",
            "updateStartTime": "", "updateEndTime": "",
            "pageIndex": page_index, "pageSize": 200,
        }}
        for attempt in range(2):
            try:
                response = execute_with_retry(
                    lambda: self._post_listing(body),
                    policy=RetryPolicy(idempotent=True),
                    service="saihe",
                    operation_name="listing",
                    safe_context={
                        "batch_size": len(asins),
                        "page": page_index,
                    },
                    sleep=self._retry_sleep,
                )
            except (httpx.HTTPError, RetryExhausted) as exc:
                cause = root_http_error(exc)
                context = safe_http_error_context(cause)
                raise SaiheApiError(
                    f"Listing request failed: {type(cause).__name__} "
                    f"({context + ', ' if context else ''}"
                    f"batch_size={len(asins)}, page={page_index})"
                ) from exc
            if response.status_code == 401:
                self._token = None
                continue
            payload = self._json(response, "GetAmazonBaseInformationList")
            if payload.get("status") != "unauthorized":
                if payload.get("status") != "success":
                    context = safe_http_response_context(response)
                    raise SaiheApiError(
                        f"Listing API reported an error ({context})"
                    )
                return payload
            self._token = None
        raise SaiheApiError("Listing API unauthorized after token refresh")

    def _post_listing(self, body: dict) -> httpx.Response:
        response = self._client.post(
            self.LISTING_PATH,
            json=body,
            headers={"Authorization": f"Bearer {self._get_token()}"},
        )
        if response.status_code != 401:
            response.raise_for_status()
        return response

    def _get_token(self) -> str:
        if self._token:
            return self._token
        try:
            response = execute_with_retry(
                self._post_token,
                policy=RetryPolicy(idempotent=True),
                service="saihe",
                operation_name="token",
                sleep=self._retry_sleep,
            )
        except (httpx.HTTPError, RetryExhausted) as exc:
            cause = root_http_error(exc)
            context = safe_http_error_context(cause)
            raise SaiheApiError(
                f"Token request failed: {type(cause).__name__}"
                f" ({context})" if context else
                f"Token request failed: {type(cause).__name__}"
            ) from exc
        payload = self._json(response, "GetToken")
        token = str(payload.get("token") or "").strip()
        if payload.get("status") != "success" or not token:
            context = safe_http_response_context(response)
            raise SaiheApiError(
                f"Token API reported an error ({context})"
                if context else "Token API reported an error"
            )
        self._token = token
        return token

    def _post_token(self) -> httpx.Response:
        response = self._client.post(self.TOKEN_PATH, json={
            "customerId": self.settings.saihe_customer_id,
            "clientId": self.settings.saihe_client_id,
            "clientSecret": self.settings.saihe_client_secret,
        })
        response.raise_for_status()
        return response

    @staticmethod
    def _json(response: httpx.Response, endpoint: str) -> dict:
        try:
            response.raise_for_status()
            return response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise SaiheApiError(f"{endpoint} returned an invalid response") from exc

    @staticmethod
    def _batches(values: list[str], size: int) -> Iterator[list[str]]:
        for index in range(0, len(values), size):
            yield values[index:index + size]
