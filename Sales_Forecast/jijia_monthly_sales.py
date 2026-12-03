from __future__ import annotations

import hashlib
import json
import time
import urllib.error
import urllib.request


class JijiaApiError(RuntimeError):
    pass


class JijiaMonthlySalesClient:
    TOKEN_PATH = "/api/open/api_token"
    SALES_PATH = "/api/open/operation/sts/listingAnalyzeMultiIndex/page"
    PAGE_SIZE = 100
    BATCH_SIZE = 20

    def __init__(
        self, base_url, app_id, app_key, *, open_url=urllib.request.urlopen,
        monotonic=time.monotonic, sleep=time.sleep, min_interval=5.0,
    ):
        self.base_url = base_url.rstrip("/")
        self.app_id = app_id
        self.app_key = app_key
        self.open_url = open_url
        self.monotonic = monotonic
        self.sleep = sleep
        self.min_interval = min_interval
        self.token = None
        self.last_completed = None

    def _request(self, path, raw_body, headers=None):
        request = urllib.request.Request(
            self.base_url + path, data=raw_body.encode("utf-8"),
            headers={"Content-Type": "application/json", **(headers or {})},
        )
        with self.open_url(request, timeout=90) as response:
            return json.loads(response.read().decode("utf-8"))

    def _get_token(self):
        if self.token:
            return self.token
        raw = json.dumps(
            {"appId": self.app_id, "appKey": self.app_key},
            ensure_ascii=False, separators=(",", ":"),
        )
        payload = self._request(self.TOKEN_PATH, raw)
        data = payload.get("data") or {}
        token = str(data.get("accessToken") or data.get("token") or "").strip()
        if not token:
            raise JijiaApiError("Jijia authentication was rejected")
        self.token = token
        return token

    def _wait(self):
        now = self.monotonic()
        if self.last_completed is not None:
            remaining = self.min_interval - (now - self.last_completed)
            if remaining > 0:
                self.sleep(remaining)

    def fetch(self, batch, start, end, page):
        body = {
            "page": page, "pagesize": self.PAGE_SIZE,
            "showCurrencyType": "USD", "isShowTotal": False,
            "groupByType": "asin", "beginDate": start,
            "endDate": end, "asinList": batch,
        }
        raw = json.dumps(body, ensure_ascii=False, separators=(",", ":"))
        sign = hashlib.md5((raw + self.app_key).encode("utf-8")).hexdigest()
        for refresh in range(2):
            self._wait()
            try:
                payload = self._request(self.SALES_PATH, raw, {
                    "accessToken": self._get_token(), "sign": sign,
                })
            except urllib.error.HTTPError as exc:
                self.last_completed = self.monotonic()
                if exc.code == 401 and refresh == 0:
                    self.token = None
                    continue
                raise JijiaApiError(f"Jijia sales request failed: HTTP {exc.code}") from None
            self.last_completed = self.monotonic()
            if str(payload.get("status", "")).lower() == "unauthorized" or payload.get("code") in (401, "401"):
                self.token = None
                continue
            data = payload.get("data")
            if not isinstance(data, dict):
                raise JijiaApiError("Jijia sales response was invalid")
            return data
        raise JijiaApiError("Jijia sales API unauthorized after token refresh")


def normalize_page(data, requested):
    source = data.get("list") or data.get("rows") or data.get("records") or []
    if not isinstance(source, list):
        raise JijiaApiError("Jijia sales rows were invalid")
    rows = []
    for item in source:
        asin = str(item.get("asin") or "").strip().upper()
        country = str(item.get("countryName") or "").strip().upper()
        units = item.get("unitsOrdered")
        if asin not in requested or not country or isinstance(units, bool) or not isinstance(units, (int, float)) or units < 0:
            raise JijiaApiError("Jijia sales row was invalid")
        site = "UK" if country in ("GB", "UK") else "US" if country == "US" else "DE"
        rows.append({
            "asin": asin, "clientSku": str(item.get("sku") or "").strip(),
            "country": country, "site": site, "salesNum": units,
        })
    total = int(data.get("total") or data.get("totalCount") or len(source))
    if total < 0:
        raise JijiaApiError("Jijia sales total was invalid")
    return rows, total
