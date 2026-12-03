from __future__ import annotations

from collections.abc import Callable, Collection, Iterator
from decimal import Decimal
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
from app.normalizer import (
    NormalizationError,
    normalize_client_sku,
    normalize_decimal,
)


class SaiheInventoryApiError(RuntimeError):
    pass


class SaiheInventoryClient:
    TOKEN_PATH = "/api/Authorize/Auth/GetToken"
    INVENTORY_PATH = (
        "/api/Product/ProductInfo/GetBatchProductInventory"
    )
    WAREHOUSE_IDS_BY_COUNTRY = {
        "US": "1005,3560",
        "DE": "963",
        "UK": "3567",
    }
    PAGE_SIZE = 500
    BATCH_SIZE = 200

    def __init__(
        self,
        settings: Settings,
        transport: httpx.BaseTransport | None = None,
        retry_sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.settings = settings
        self._client = httpx.Client(
            base_url=settings.saihe_base_url,
            transport=transport,
            timeout=30,
        )
        self._token: str | None = None
        self._retry_sleep = retry_sleep

    def get_inventory(
        self, client_skus: Collection[str], country: str
    ) -> dict[str, Decimal]:
        normalized_country = str(country).strip().upper()
        try:
            warehouse_ids = self.WAREHOUSE_IDS_BY_COUNTRY[
                normalized_country
            ]
        except KeyError:
            raise ValueError(
                f"unsupported inventory country: {country}"
            ) from None
        normalized = sorted({
            sku
            for value in client_skus
            if (sku := normalize_client_sku(value))
        })
        result = {
            sku: Decimal("0") for sku in normalized
        }
        for batch in self._batches(
            normalized, self.BATCH_SIZE
        ):
            self._load_batch(batch, result, warehouse_ids)
        return result

    def _load_batch(
        self,
        batch: list[str],
        result: dict[str, Decimal],
        warehouse_ids: str,
    ) -> None:
        requested = set(batch)
        page_number = 1
        seen_rows = 0
        while True:
            data = self._request_page(
                batch, page_number, warehouse_ids
            )
            try:
                current = _field(data, "currentPage")
                total_pages = _field(data, "totalPages")
                page_size = _field(data, "pageSize")
                total_count = _field(data, "totalCount")
                rows = _field(data, "productInventoryList")
                if (
                    type(current) is not int
                    or type(total_pages) is not int
                    or type(page_size) is not int
                    or type(total_count) is not int
                    or current != page_number
                    or total_pages < 0
                    or page_size <= 0
                    or total_count < 0
                    or not isinstance(rows, list)
                ):
                    raise ValueError
                for row in rows:
                    sku = normalize_client_sku(
                        _field(row, "clientSKU")
                    )
                    if sku not in requested:
                        raise SaiheInventoryApiError(
                            "Inventory response contained unrequested SKU"
                        )
                    result[sku] += normalize_decimal(
                        _field(row, "goodNum")
                    )
                seen_rows += len(rows)
                if page_number >= total_pages:
                    if seen_rows != total_count:
                        raise ValueError
                    return
                page_number += 1
            except SaiheInventoryApiError:
                raise
            except (
                KeyError,
                TypeError,
                ValueError,
                NormalizationError,
            ):
                raise SaiheInventoryApiError(
                    "Inventory response was invalid"
                ) from None

    def _request_page(
        self,
        batch: list[str],
        page_number: int,
        warehouse_ids: str,
    ) -> dict:
        body = {
            "language": "zh_CN",
            "input": {
                "customerID": self.settings.saihe_customer_id,
                "startTime": "",
                "endTime": "",
                "sku": "",
                "clientSKU": ",".join(batch),
                "warehouseID": warehouse_ids,
                "orderSourceSKU": "",
                "orderSourceID": 0,
                "asin": "",
                "fnsku": "",
                "pageSize": self.PAGE_SIZE,
                "currentPage": page_number,
            },
        }
        for _ in range(2):
            try:
                response = execute_with_retry(
                    lambda: self._post_inventory(body),
                    policy=RetryPolicy(idempotent=True),
                    service="saihe",
                    operation_name="inventory",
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
                if payload.get("status") == "unauthorized":
                    self._token = None
                    continue
                if payload.get("status") != "success":
                    context = safe_http_response_context(response)
                    raise SaiheInventoryApiError(
                        f"Inventory API reported an error ({context})"
                    )
                data = payload.get("data")
                if not isinstance(data, dict):
                    raise SaiheInventoryApiError(
                        "Inventory response was invalid"
                    )
                return data
            except SaiheInventoryApiError:
                raise
            except (httpx.HTTPError, RetryExhausted) as exc:
                cause = root_http_error(exc)
                context = safe_http_error_context(cause)
                raise SaiheInventoryApiError(
                    "Inventory request failed: "
                    f"{type(cause).__name__} "
                    f"({context + ', ' if context else ''}"
                    f"batch_size={len(batch)}, page={page_number})"
                ) from exc
            except (ValueError, TypeError) as exc:
                raise SaiheInventoryApiError(
                    "Inventory response parsing failed: "
                    f"{type(exc).__name__} "
                    f"(batch_size={len(batch)}, page={page_number})"
                ) from None
        raise SaiheInventoryApiError(
            "Inventory API unauthorized after token refresh"
        )

    def _post_inventory(self, body: dict) -> httpx.Response:
        response = self._client.post(
            self.INVENTORY_PATH,
            json=body,
            headers={
                "Authorization": f"Bearer {self._get_token()}",
                "Content-Type": "application/json",
            },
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
                operation_name="inventory_token",
                sleep=self._retry_sleep,
            )
            payload = response.json()
            token = str(payload.get("token") or "").strip()
            if payload.get("status") != "success" or not token:
                context = safe_http_response_context(response)
                raise SaiheInventoryApiError(
                    f"Inventory authentication was rejected ({context})"
                    if context else "Inventory authentication was rejected"
                )
            self._token = token
            return token
        except SaiheInventoryApiError:
            raise
        except (
            httpx.HTTPError,
            RetryExhausted,
            ValueError,
            TypeError,
        ) as exc:
            cause = root_http_error(exc)
            context = safe_http_error_context(cause)
            raise SaiheInventoryApiError(
                "Inventory authentication failed: "
                f"{type(cause).__name__}"
                f" ({context})" if context else
                "Inventory authentication failed: "
                f"{type(cause).__name__}"
            ) from exc

    def _post_token(self) -> httpx.Response:
        response = self._client.post(
            self.TOKEN_PATH,
            json={
                "customerId": self.settings.saihe_customer_id,
                "clientId": self.settings.saihe_client_id,
                "clientSecret": self.settings.saihe_client_secret,
            },
        )
        response.raise_for_status()
        return response

    @staticmethod
    def _batches(
        values: list[str], size: int
    ) -> Iterator[list[str]]:
        for index in range(0, len(values), size):
            yield values[index:index + size]


def _field(value: dict, name: str):
    if name in value:
        return value[name]
    return value[name[0].upper() + name[1:]]
