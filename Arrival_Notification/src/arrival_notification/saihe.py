from __future__ import annotations

import time
from datetime import datetime

import requests

from .config import SaiheConfig
from .models import OrderDetail, OrderLine


class SaiheApiError(RuntimeError): pass
class SaiheProtocolError(SaiheApiError): pass


class SaiheClient:
    def __init__(self, config: SaiheConfig, session=None):
        self.config = config
        self.session = session or requests.Session()
        self._token: str | None = None

    def _request_body(self, path: str, payload: dict, headers: dict[str, str] | None = None) -> dict:
        last_error = None
        for attempt in range(self.config.retry_count + 1):
            try:
                response = self.session.post(
                    self.config.base_url + path, json=payload,
                    headers=headers or {},
                    timeout=(self.config.connect_timeout, self.config.read_timeout),
                )
                response.raise_for_status()
                return response.json()
            except (requests.ConnectionError, requests.Timeout) as exc:
                last_error = exc
                if attempt < self.config.retry_count: time.sleep(0.25 * (2 ** attempt))
        raise SaiheApiError("Saihe request unavailable") from last_error

    def _authenticate(self) -> str:
        body = self._request_body("/api/Authorize/Auth/GetToken", {
            "customerId": self.config.customer_id,
            "clientId": self.config.client_id,
            "clientSecret": self.config.client_secret,
        })
        token = body.get("token")
        if body.get("status") != "success" or not isinstance(token, str) or not token:
            raise SaiheApiError("Saihe authentication failed")
        self._token = token
        return token

    def _post(self, path: str, payload: dict) -> dict:
        refreshed = False
        while True:
            token = self._token or self._authenticate()
            body = self._request_body(path, payload, {"Authorization": f"Bearer {token}"})
            if body.get("status") == "unauthorized" and not refreshed:
                self._token = None
                self._authenticate()
                refreshed = True
                continue
            if body.get("status") != "success":
                raise SaiheApiError(str(body.get("message") or "Saihe request failed"))
            if not isinstance(body.get("data"), dict):
                raise SaiheProtocolError("missing response data")
            return body["data"]

    def list_updated(self, start: datetime, end: datetime) -> list[dict]:
        result, token, seen = [], 0, set()
        while True:
            data = self._post("/api/Order/OrderInfo/GetStockOrders", {"language":"zh_CN","input":{
                "customerID": self.config.customer_id, "orderCode":"",
                "startTime": start.strftime("%Y-%m-%d %H:%M:%S"), "endTime": end.strftime("%Y-%m-%d %H:%M:%S"),
                "orderSourceType":0, "nextToken":token, "clientOrderCode":"", "orderListStatus":"All",
                "stockOrderType":self.config.stock_order_type}})
            result.extend({key[0].lower() + key[1:]: value for key, value in raw.items()}
                          for raw in self._field(data, "orderInfoList", []) or [])
            next_token = int(self._field(data, "nextToken", 0) or 0)
            if next_token <= 0: return result
            if next_token in seen: raise SaiheProtocolError("nextToken cycle")
            seen.add(next_token); token = next_token

    @staticmethod
    def _field(raw: dict, name: str, default=None):
        if name in raw:
            return raw[name]
        pascal_name = name[0].upper() + name[1:]
        return raw.get(pascal_name, default)

    @staticmethod
    def _detail(raw: dict) -> OrderDetail:
        parse = datetime.fromisoformat
        field = SaiheClient._field
        return OrderDetail(str(field(raw, "orderCode")), str(field(raw, "orderDescription", "") or ""),
            str(field(raw, "serviceAdminName", "") or ""), parse(field(raw, "addTime")), parse(field(raw, "updateTime")),
            tuple(OrderLine(str(field(x, "sku", x.get("SKU", "")) or ""), int(field(x, "productNum", 0) or 0))
                  for x in field(raw, "orderList", []) or []))

    def get_order(self, order_code: str) -> OrderDetail:
        data = self._post("/api/Order/OrderInfo/GetStockOrders", {"language":"zh_CN","input":{
            "customerID":self.config.customer_id,"orderCode":order_code,"startTime":"","endTime":"",
            "orderSourceType":0,"nextToken":0,"clientOrderCode":"","orderListStatus":"All","stockOrderType":1}})
        matches = [x for x in self._field(data, "orderInfoList", []) or []
                   if str(self._field(x, "orderCode")) == order_code]
        if len(matches) != 1: raise SaiheProtocolError(f"order lookup mismatch: {order_code}")
        return self._detail(matches[0])

    def get_inventory(self, skus: list[str]) -> dict[str, int]:
        inventory: dict[str, int] = {}
        for offset in range(0, len(skus), self.config.sku_batch_size):
            batch = skus[offset:offset+self.config.sku_batch_size]; page = 1
            while True:
                data = self._post("/api/Product/ProductInfo/GetBatchProductInventory", {"language":"zh_CN","input":{
                    "customerID":self.config.customer_id,"startTime":"","endTime":"","sku":",".join(batch),
                    "clientSKU":"","warehouseID":self.config.warehouse_id,"orderSourceSKU":"","orderSourceID":0,
                    "asin":"","fnsku":"","pageSize":self.config.sku_batch_size,"currentPage":page}})
                for item in self._field(data, "productInventoryList", []) or []:
                    sku = str(self._field(item, "sku", item.get("SKU", "")) or "")
                    if sku in inventory: raise SaiheProtocolError(f"duplicate inventory SKU: {sku}")
                    inventory[sku] = int(self._field(item, "goodNum"))
                if page >= int(self._field(data, "totalPages", 1) or 1): break
                page += 1
        return inventory
