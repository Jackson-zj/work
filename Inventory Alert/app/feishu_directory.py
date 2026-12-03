from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Callable
import json
import time

import httpx

from app.config import Settings
from app.http_retry import (
    RetryExhausted,
    RetryPolicy,
    execute_with_retry,
    safe_http_error_context,
    safe_http_response_context,
)


_TRANSIENT_HTTP_STATUSES = {408, 429, 500, 502, 503, 504}


class OperatorResolutionError(ValueError):
    pass


class FeishuDirectoryError(RuntimeError):
    pass


class FeishuDirectoryClient:
    _BASE_URL = "https://open.feishu.cn/open-apis"
    _PAGE_SIZE = 50

    def __init__(
        self,
        settings: Settings,
        transport=None,
        retry_sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._app_id = settings.feishu_app_id
        self._app_secret = settings.feishu_app_secret
        self._client = httpx.Client(transport=transport, timeout=15)
        self._tenant_token = None
        self._tenant_token_expires_at = 0.0
        self._retry_sleep = retry_sleep

    def resolve_operator_ids(self, names: set[str]) -> dict[str, str]:
        """Return visible active matches; omit missing users, propagate query errors."""
        normalized = {name.strip() for name in names}
        if "" in normalized:
            raise OperatorResolutionError("blank operator name")
        wanted = normalized
        if not wanted:
            return {}
        matches: dict[str, set[str]] = defaultdict(set)
        department_ids, direct_user_ids = self._visible_scope()
        departments = deque(department_ids)
        seen_departments: set[str] = set()
        seen_users: set[str] = set()
        missing_user_names = False

        def collect(user: dict, fallback_user_id: str = "") -> None:
            nonlocal missing_user_names
            user_id = str(
                user.get("open_id")
                or user.get("user_id")
                or fallback_user_id
            )
            if not user_id or user_id in seen_users:
                return
            seen_users.add(user_id)
            status = user.get("status") or {}
            active = bool(status.get("is_activated", True))
            resigned = bool(status.get("is_resigned", False))
            exited = bool(status.get("is_exited", False))
            if not active or resigned or exited:
                return
            name = str(user.get("name", "")).strip()
            if not name:
                missing_user_names = True
                return
            if name in wanted:
                matches[name].add(user_id)

        for user_id in direct_user_ids:
            collect(self._user(user_id), user_id)
        while departments:
            department_id = departments.popleft()
            if department_id in seen_departments:
                continue
            seen_departments.add(department_id)
            for user in self._department_users(department_id):
                collect(user)
            departments.extend(self._child_department_ids(department_id))
        result: dict[str, str] = {}
        for name in sorted(wanted):
            candidates = matches.get(name, set())
            if not candidates:
                if missing_user_names:
                    raise FeishuDirectoryError(
                        "Feishu user names are unavailable; enable user basic "
                        "information permission and publish the app version"
                    )
                continue
            if len(candidates) != 1:
                raise OperatorResolutionError(f"operator is ambiguous: {name}")
            result[name] = next(iter(candidates))
        return result

    def _visible_scope(self) -> tuple[list[str], list[str]]:
        departments: list[str] = []
        users: list[str] = []
        page_token = None
        while True:
            params = {
                "department_id_type": "open_department_id",
                "user_id_type": "open_id",
                "page_size": 100,
            }
            if page_token:
                params["page_token"] = page_token
            payload = self._request(
                "GET", "/contact/v3/scopes", params=params
            )
            data = payload.get("data", {})
            try:
                departments.extend(
                    str(value) for value in data.get("department_ids", [])
                )
                users.extend(str(value) for value in data.get("user_ids", []))
                if not data.get("has_more"):
                    return departments, users
                page_token = str(data["page_token"])
            except (AttributeError, KeyError, TypeError):
                raise FeishuDirectoryError(
                    "Feishu visible scope response was invalid"
                ) from None

    def _user(self, user_id: str) -> dict:
        payload = self._request(
            "GET",
            f"/contact/v3/users/{user_id}",
            params={"user_id_type": "open_id"},
        )
        try:
            user = payload["data"]["user"]
        except (KeyError, TypeError):
            raise FeishuDirectoryError(
                "Feishu user detail response was invalid"
            ) from None
        if not isinstance(user, dict):
            raise FeishuDirectoryError(
                "Feishu user detail response was invalid"
            )
        return user

    def _child_department_ids(self, department_id: str) -> list[str]:
        path = f"/contact/v3/departments/{department_id}/children"
        return [
            str(item["open_department_id"])
            for item in self._paged_get(path, {
                "department_id_type": "open_department_id",
                "page_size": self._PAGE_SIZE,
            })
        ]

    def _department_users(self, department_id: str) -> list[dict]:
        return self._paged_get("/contact/v3/users/find_by_department", {
            "department_id": department_id,
            "department_id_type": "open_department_id",
            "user_id_type": "open_id",
            "page_size": self._PAGE_SIZE,
        })

    def _paged_get(self, path: str, params: dict) -> list[dict]:
        items: list[dict] = []
        page_token = None
        while True:
            query = dict(params)
            if page_token:
                query["page_token"] = page_token
            data = self._request("GET", path, params=query).get("data", {})
            items.extend(data.get("items", []))
            if not data.get("has_more"):
                return items
            page_token = str(data["page_token"])

    def _get_tenant_token(self) -> str:
        now = time.monotonic()
        if self._tenant_token and now < self._tenant_token_expires_at:
            return self._tenant_token
        try:
            response = execute_with_retry(
                self._request_token,
                policy=RetryPolicy(idempotent=True),
                service="feishu",
                operation_name="directory_token",
                sleep=self._retry_sleep,
            )
            payload = self._decode_json(response)
            if not response.is_success or payload.get("code") != 0:
                context = safe_http_response_context(response)
                raise FeishuDirectoryError(
                    f"Feishu authentication was rejected ({context})"
                )
            self._tenant_token = str(payload["tenant_access_token"])
            self._tenant_token_expires_at = (
                now + max(0, int(payload.get("expire", 7200)) - 60)
            )
            return self._tenant_token
        except FeishuDirectoryError:
            raise
        except (
            httpx.HTTPError,
            RetryExhausted,
            ValueError,
            KeyError,
            TypeError,
        ):
            raise FeishuDirectoryError("Feishu authentication failed") from None

    def _request_token(self) -> httpx.Response:
        response = self._client.post(
            f"{self._BASE_URL}/auth/v3/tenant_access_token/internal",
            json={"app_id": self._app_id, "app_secret": self._app_secret},
        )
        if response.status_code in _TRANSIENT_HTTP_STATUSES:
            response.raise_for_status()
        return response

    def _request(self, method: str, path: str, **kwargs) -> dict:
        try:
            response = execute_with_retry(
                lambda: self._request_once(method, path, kwargs),
                policy=RetryPolicy(idempotent=method.upper() == "GET"),
                service="feishu",
                operation_name=self._operation(path),
                sleep=self._retry_sleep,
            )
        except (httpx.HTTPError, RetryExhausted) as exc:
            context = safe_http_error_context(exc)
            suffix = f" ({context})" if context else ""
            raise FeishuDirectoryError(
                f"Feishu directory request failed{suffix}"
            ) from exc
        try:
            payload = self._decode_json(response)
        except ValueError:
            raise FeishuDirectoryError(
                "Feishu directory response was invalid"
            ) from None
        if not response.is_success or payload.get("code") != 0:
            code = payload.get("code", "unknown")
            operation = self._operation(path)
            raise FeishuDirectoryError(
                f"Feishu directory request was rejected: {operation} "
                f"(HTTP {response.status_code}, code {code})"
            )
        return payload

    def _request_once(
        self, method: str, path: str, kwargs: dict
    ) -> httpx.Response:
        response = self._client.request(
            method,
            f"{self._BASE_URL}{path}",
            headers={"Authorization": f"Bearer {self._get_tenant_token()}"},
            **kwargs,
        )
        if response.status_code in _TRANSIENT_HTTP_STATUSES:
            response.raise_for_status()
        return response

    @staticmethod
    def _decode_json(response: httpx.Response) -> dict:
        payload = json.loads(response.content.decode("utf-8-sig"))
        if not isinstance(payload, dict):
            raise ValueError("response must be an object")
        return payload

    @staticmethod
    def _operation(path: str) -> str:
        if path == "/contact/v3/scopes":
            return "visible scope"
        if path == "/contact/v3/users/find_by_department":
            return "department users"
        if "/departments/" in path:
            return "department children"
        if "/contact/v3/users/" in path:
            return "user detail"
        return "directory"
