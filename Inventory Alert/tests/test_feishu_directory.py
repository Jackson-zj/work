import json

import httpx
import pytest

from app.config import Settings


def test_directory_read_retries_transient_transport_error(tmp_path):
    from app.feishu_directory import FeishuDirectoryClient

    scope_calls = 0

    def handler(request):
        nonlocal scope_calls
        if request.url.path.endswith("tenant_access_token/internal"):
            return httpx.Response(200, json={
                "code": 0,
                "tenant_access_token": "token",
                "expire": 7200,
            })
        scope_calls += 1
        if scope_calls == 1:
            raise httpx.ReadTimeout("timed out", request=request)
        return httpx.Response(200, json={
            "code": 0,
            "data": {"department_ids": [], "user_ids": []},
        })

    result = FeishuDirectoryClient(
        settings(tmp_path),
        transport=httpx.MockTransport(handler),
        retry_sleep=lambda _seconds: None,
    )._visible_scope()

    assert result == ([], [])
    assert scope_calls == 2


def test_directory_token_http_error_reports_safe_response_context(tmp_path):
    from app.feishu_directory import FeishuDirectoryClient, FeishuDirectoryError

    transport = httpx.MockTransport(lambda request: httpx.Response(
        400,
        headers={"x-tt-logid": "trace_DIR-1"},
        json={"code": 46001, "msg": "鉴权错误 secret=hidden"},
    ))

    with pytest.raises(FeishuDirectoryError) as error:
        FeishuDirectoryClient(
            settings(tmp_path), transport=transport
        )._visible_scope()

    text = str(error.value)
    assert "HTTP 400" in text
    assert "code=46001" in text
    assert "log_id=trace_DIR-1" in text
    assert "鉴权错误" in text
    assert "hidden" not in text


def test_directory_retry_exhaustion_reports_http_context(tmp_path):
    from app.feishu_directory import FeishuDirectoryClient, FeishuDirectoryError

    def handler(request):
        if request.url.path.endswith("tenant_access_token/internal"):
            return httpx.Response(200, json={
                "code": 0,
                "tenant_access_token": "token",
                "expire": 7200,
            })
        return httpx.Response(
            503,
            headers={"x-tt-logid": "trace_DIR-2"},
            json={"code": 46002, "msg": "服务繁忙 token=hidden"},
        )

    with pytest.raises(FeishuDirectoryError) as error:
        FeishuDirectoryClient(
            settings(tmp_path),
            transport=httpx.MockTransport(handler),
            retry_sleep=lambda _seconds: None,
        )._visible_scope()

    text = str(error.value)
    assert "HTTP 503" in text
    assert "code=46002" in text
    assert "log_id=trace_DIR-2" in text
    assert "服务繁忙" in text
    assert "hidden" not in text


def settings(tmp_path):
    return Settings(
        "https://example.test", 1536, "id", "secret",
        "https://example.test/hook", "cli_test", "app-secret", "folder-token",
        sales_plan_file_path=tmp_path / "plan.xlsx",
        state_db_path=tmp_path / "state.db",
    )


def bom_response(payload):
    return httpx.Response(
        200,
        content=b"\xef\xbb\xbf" + json.dumps(payload).encode(),
        headers={"content-type": "application/json; charset=utf-8"},
    )


def test_resolves_user_granted_directly_without_root_department_access(tmp_path):
    from app.feishu_directory import FeishuDirectoryClient

    paths = []

    def handler(request):
        paths.append(request.url.path)
        if request.url.path.endswith("/tenant_access_token/internal"):
            return httpx.Response(200, json={
                "code": 0, "tenant_access_token": "token", "expire": 7200,
            })
        if request.url.path.endswith("/contact/v3/scopes"):
            return bom_response({"code": 0, "data": {
                "user_ids": ["ou-direct"],
                "department_ids": [],
                "has_more": False,
            }})
        if request.url.path.endswith("/contact/v3/users/ou-direct"):
            return bom_response({"code": 0, "data": {
                "user": {
                    "name": "张三",
                    "open_id": "ou-direct",
                    "status": {
                        "is_activated": True,
                        "is_resigned": False,
                        "is_exited": False,
                    },
                },
            }})
        raise AssertionError(f"unexpected directory request: {request.url.path}")

    result = FeishuDirectoryClient(
        settings(tmp_path), httpx.MockTransport(handler)
    ).resolve_operator_ids({"张三"})

    assert result == {"张三": "ou-direct"}
    assert not any("/departments/0/" in path for path in paths)


def test_missing_user_name_reports_required_field_permission(tmp_path):
    from app.feishu_directory import FeishuDirectoryClient, FeishuDirectoryError

    def handler(request):
        if request.url.path.endswith("/tenant_access_token/internal"):
            return httpx.Response(200, json={
                "code": 0, "tenant_access_token": "token", "expire": 7200,
            })
        if request.url.path.endswith("/contact/v3/scopes"):
            return bom_response({"code": 0, "data": {
                "user_ids": ["ou-direct"],
                "department_ids": [],
                "has_more": False,
            }})
        return bom_response({"code": 0, "data": {
            "user": {"open_id": "ou-direct"},
        }})

    with pytest.raises(
        FeishuDirectoryError,
        match="enable user basic information permission",
    ):
        FeishuDirectoryClient(
            settings(tmp_path), httpx.MockTransport(handler)
        ).resolve_operator_ids({"张三"})


def test_rejected_directory_request_keeps_safe_status_and_code(tmp_path):
    from app.feishu_directory import FeishuDirectoryClient, FeishuDirectoryError

    def handler(request):
        if request.url.path.endswith("/tenant_access_token/internal"):
            return httpx.Response(200, json={
                "code": 0, "tenant_access_token": "token", "expire": 7200,
            })
        return httpx.Response(403, json={
            "code": 40004,
            "msg": "private upstream response",
        })

    with pytest.raises(FeishuDirectoryError) as error:
        FeishuDirectoryClient(
            settings(tmp_path), httpx.MockTransport(handler)
        ).resolve_operator_ids({"张三"})

    assert "visible scope" in str(error.value)
    assert "HTTP 403, code 40004" in str(error.value)
    assert "private upstream response" not in str(error.value)


def test_resolves_unique_names_across_department_pages_and_deduplicates_membership(tmp_path):
    from app.feishu_directory import FeishuDirectoryClient

    requests = []

    def handler(request):
        requests.append(request)
        if request.url.path.endswith("/tenant_access_token/internal"):
            return httpx.Response(200, json={
                "code": 0, "tenant_access_token": "token", "expire": 7200,
            })
        if request.url.path.endswith("/contact/v3/scopes"):
            return httpx.Response(200, json={"code": 0, "data": {
                "user_ids": [],
                "department_ids": ["0"],
                "has_more": False,
            }})
        if request.url.path.endswith("/departments/0/children"):
            return httpx.Response(200, json={"code": 0, "data": {
                "items": [{"open_department_id": "od-sales"}],
                "has_more": False,
            }})
        if request.url.path.endswith("/departments/od-sales/children"):
            return httpx.Response(200, json={"code": 0, "data": {
                "items": [], "has_more": False,
            }})
        department_id = request.url.params["department_id"]
        users = (
            [{"name": "张三", "user_id": "ou-zhang",
              "status": {"is_resigned": False, "is_activated": True}}]
            if department_id in {"0", "od-sales"} else []
        )
        return httpx.Response(200, json={"code": 0, "data": {
            "items": users, "has_more": False,
        }})

    result = FeishuDirectoryClient(
        settings(tmp_path), httpx.MockTransport(handler)
    ).resolve_operator_ids({"张三"})

    assert result == {"张三": "ou-zhang"}
    assert any(
        request.url.path.endswith("/contact/v3/users/find_by_department")
        and request.url.params["user_id_type"] == "open_id"
        for request in requests
    )


@pytest.mark.parametrize("names, users, message", [
    ({" "}, [], "blank operator name"),
    (
        {"张三"},
        [
            {"name": "张三", "user_id": "ou-one", "status": {"is_activated": True}},
            {"name": "张三", "user_id": "ou-two", "status": {"is_activated": True}},
        ],
        "operator is ambiguous: 张三",
    ),
])
def test_rejects_blank_and_ambiguous_names(tmp_path, names, users, message):
    from app.feishu_directory import FeishuDirectoryClient, OperatorResolutionError

    def handler(request):
        if request.url.path.endswith("/tenant_access_token/internal"):
            return httpx.Response(200, json={
                "code": 0, "tenant_access_token": "token", "expire": 7200,
            })
        if request.url.path.endswith("/contact/v3/scopes"):
            return httpx.Response(200, json={"code": 0, "data": {
                "user_ids": [],
                "department_ids": ["0"],
                "has_more": False,
            }})
        if "/departments/" in request.url.path:
            return httpx.Response(200, json={"code": 0, "data": {
                "items": [], "has_more": False,
            }})
        return httpx.Response(200, json={"code": 0, "data": {
            "items": users, "has_more": False,
        }})

    with pytest.raises(OperatorResolutionError, match=message):
        FeishuDirectoryClient(
            settings(tmp_path), httpx.MockTransport(handler)
        ).resolve_operator_ids(names)


@pytest.mark.parametrize("status", [None, {"is_resigned": True}, {"is_exited": True}, {"is_activated": False}])
def test_missing_or_departed_operator_does_not_block_active_operator(tmp_path, monkeypatch, status):
    from app.feishu_directory import FeishuDirectoryClient

    client = FeishuDirectoryClient(settings(tmp_path))
    users = [{"name": "在职人员", "open_id": "ou-active"}]
    if status is not None:
        users.append({"name": "袁雨彤", "open_id": "ou-departed", "status": status})
    monkeypatch.setattr(client, "_visible_scope", lambda: (["0"], []))
    monkeypatch.setattr(client, "_department_users", lambda _: users)
    monkeypatch.setattr(client, "_child_department_ids", lambda _: [])

    assert client.resolve_operator_ids({"袁雨彤", "在职人员"}) == {"在职人员": "ou-active"}
