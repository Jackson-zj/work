# Feishu Base Resilience Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Retry explicitly transient Feishu Base failures with safe diagnostics and stop no-op “运营” updates by comparing stable person IDs.

**Architecture:** Keep retry classification, operation naming, redaction, and bounded backoff inside `FeishuBaseClient._request()` so callers and synchronization order remain unchanged. Normalize only the “运营” field at the pure inventory-planning boundary; preserve the existing Base write payload shape.

**Tech Stack:** Python 3.11+, `httpx`, `logging`, `pytest`

## Global Constraints

- Each Base HTTP request is attempted at most three times.
- Retry delays are exactly 1 second and 2 seconds.
- Retry only HTTP 429, HTTP 500–599, transient `httpx` transport exceptions, and Feishu business code `99991400`.
- Do not retry permission, parameter, schema, unknown business-code, or invalid-JSON failures.
- Never log Authorization, App ID, App Secret, Folder Token, Base Token, Table ID, Field ID, Workflow ID, Record ID, request bodies, complete URLs, or complete response bodies.
- User-facing exceptions may contain only a fixed operation name, error category/status/code, and `log_id`; they may not contain the raw Feishu `msg`.
- Normalize “运营” only for comparison; continue writing `[{"id": "<open_id>"}]`.
- Preserve the existing create → update → delete ordering.
- Leave the unrelated uncommitted `README.md` change untouched.

---

## File Structure

- Modify `app/inventory_sync.py`: add person-ID normalization and field-aware comparison for “运营”.
- Modify `tests/test_inventory_sync.py`: prove equivalent expanded person objects do not create updates and real differences still do.
- Modify `app/feishu_base.py`: add fixed operation names, safe diagnostics, error classification, bounded retries, and injected sleeping.
- Modify `tests/test_feishu_base.py`: cover retry success/exhaustion, permanent failures, HTTP/network classification, invalid JSON, and redaction.

---

### Task 1: Normalize “运营” Before Comparing Records

**Files:**
- Modify: `tests/test_inventory_sync.py`
- Modify: `app/inventory_sync.py:138-168`
- Modify: `app/inventory_sync.py:223-240`

**Interfaces:**
- Consumes: person cells shaped as `None`, `list[str]`, or `list[dict[str, str]]`.
- Produces: `_person_ids(value: object) -> tuple[str, ...] | None`.
- Produces: `_same_business_value(name: str, remote: object, desired: object) -> bool`.
- Preserves: `build_inventory_fields(...)` output `[{"id": "<open_id>"}]`.

- [ ] **Step 1: Add failing tests for stable person-ID comparison**

Append these tests to `tests/test_inventory_sync.py`:

```python
def matching_remote_fields(operator):
    from app.inventory_sync import build_inventory_fields

    fields = build_inventory_fields(evaluation(), {"张三": "ou-zhang"})
    return {
        **fields,
        "运营": operator,
        "开始预警时间": "2026-07-20 08:00:00",
    }


@pytest.mark.parametrize(
    "remote_operator",
    [
        [{"id": "ou-zhang", "name": "张三", "email": "masked@example.test"}],
        ["ou-zhang"],
    ],
)
def test_matching_operator_id_ignores_remote_display_attributes(
    remote_operator,
):
    from app.inventory_sync import RemoteAlertRecord, plan_inventory_sync

    remote = RemoteAlertRecord(
        "rec1", matching_remote_fields(remote_operator)
    )

    plan = plan_inventory_sync(
        [evaluation()], [remote], NOW, {"张三": "ou-zhang"}
    )

    assert plan.updates == ()


@pytest.mark.parametrize(
    "remote_operator",
    [
        [{"id": "ou-other", "name": "其他人"}],
        [],
        [{"name": "缺少 ID"}],
    ],
)
def test_changed_or_invalid_operator_still_updates(remote_operator):
    from app.inventory_sync import RemoteAlertRecord, plan_inventory_sync

    remote = RemoteAlertRecord(
        "rec1", matching_remote_fields(remote_operator)
    )

    plan = plan_inventory_sync(
        [evaluation()], [remote], NOW, {"张三": "ou-zhang"}
    )

    assert plan.updates == (
        ("rec1", {"运营": [{"id": "ou-zhang"}]}),
    )


def test_matching_operator_id_does_not_hide_other_business_changes():
    from app.inventory_sync import RemoteAlertRecord, plan_inventory_sync

    fields = matching_remote_fields([
        {"id": "ou-zhang", "name": "张三"}
    ])
    fields["预计缺口"] = 79

    plan = plan_inventory_sync(
        [evaluation()],
        [RemoteAlertRecord("rec1", fields)],
        NOW,
        {"张三": "ou-zhang"},
    )

    assert plan.updates == (("rec1", {"预计缺口": 80}),)
```

- [ ] **Step 2: Run the focused tests and verify RED**

Run:

```powershell
& .\.venv\Scripts\python.exe -m pytest `
  tests/test_inventory_sync.py `
  -k "operator_id or changed_or_invalid_operator" -q `
  --basetemp "$env:TEMP\inventory-alert-plan-$PID" `
  -p no:cacheprovider
```

Expected: FAIL because the current dictionary comprehension compares complete remote and desired person values.

- [ ] **Step 3: Implement minimal person normalization**

Extend the existing cell type alias:

```python
SheetCell: TypeAlias = (
    str | int | None | list[str] | list[dict[str, str]]
)
```

Add these helpers after `_is_blank()` in `app/inventory_sync.py`:

```python
def _person_ids(value: object) -> tuple[str, ...] | None:
    if value is None:
        return ()
    if not isinstance(value, Sequence) or isinstance(
        value, (str, bytes, bytearray)
    ):
        return None
    result: list[str] = []
    for item in value:
        if isinstance(item, str):
            person_id = item.strip()
        elif isinstance(item, Mapping):
            raw_id = item.get("id")
            person_id = raw_id.strip() if isinstance(raw_id, str) else ""
        else:
            return None
        if not person_id:
            return None
        result.append(person_id)
    return tuple(result)


def _same_business_value(
    name: str, remote: object, desired: object
) -> bool:
    if name != "运营":
        return remote == desired
    remote_ids = _person_ids(remote)
    desired_ids = _person_ids(desired)
    return (
        remote_ids is not None
        and desired_ids is not None
        and remote_ids == desired_ids
    )
```

Replace the comparison in `plan_inventory_sync()` with:

```python
        changed = {
            name: value
            for name, value in business_fields.items()
            if not _same_business_value(
                name, existing.fields.get(name), value
            )
        }
```

- [ ] **Step 4: Run synchronization tests and verify GREEN**

Run:

```powershell
& .\.venv\Scripts\python.exe -m pytest `
  tests/test_inventory_sync.py -q `
  --basetemp "$env:TEMP\inventory-alert-plan-$PID" `
  -p no:cacheprovider
```

Expected: all `tests/test_inventory_sync.py` tests pass.

- [ ] **Step 5: Commit the person-field fix**

```powershell
git add app/inventory_sync.py tests/test_inventory_sync.py
git commit -m "fix: compare Base operators by person id"
```

---

### Task 2: Add Safe Base Error Context Without Retrying Permanent Failures

**Files:**
- Modify: `tests/test_feishu_base.py`
- Modify: `app/feishu_base.py:1-24`
- Modify: `app/feishu_base.py:153-166`
- Modify: `app/feishu_base.py:681-697`

**Interfaces:**
- Produces: `_operation_name(method: str, path: str) -> str`.
- Produces: `_log_id(response: httpx.Response, payload: object = None) -> str`.
- Produces: `FeishuBaseClient._safe_message(message: object, path: str, kwargs: dict) -> str`.
- Changes constructor to `FeishuBaseClient(settings, transport=None, *, sleep=time.sleep)`.
- Preserves all existing public Base methods.

- [ ] **Step 1: Add failing tests for operation context and permanent errors**

Add `import logging` near the top of `tests/test_feishu_base.py`, then append:

```python
def empty_record_page():
    return {
        "data": [],
        "fields": [],
        "field_id_list": [],
        "record_id_list": [],
        "has_more": False,
    }


def test_permanent_business_error_reports_safe_context_without_retry(
    tmp_path,
):
    from app.feishu_base import FeishuBaseClient, FeishuBaseError

    attempts = 0

    def handler(request):
        nonlocal attempts
        if request.url.path.endswith("/tenant_access_token/internal"):
            return token_response()
        attempts += 1
        return httpx.Response(
            200,
            headers={"x-tt-logid": "log-permanent"},
            json={
                "code": 800004006,
                "msg": "param limit must be between 1 and 200",
            },
        )

    with pytest.raises(
        FeishuBaseError,
        match=(
            r"operation=records\.list code=800004006 "
            r"log_id=log-permanent"
        ),
    ):
        FeishuBaseClient(
            settings(tmp_path),
            httpx.MockTransport(handler),
            sleep=lambda _: None,
        ).list_inventory_records(metadata())

    assert attempts == 1


def test_invalid_json_is_not_retried(tmp_path):
    from app.feishu_base import FeishuBaseClient, FeishuBaseError

    attempts = 0

    def handler(request):
        nonlocal attempts
        if request.url.path.endswith("/tenant_access_token/internal"):
            return token_response()
        attempts += 1
        return httpx.Response(
            200,
            headers={"x-tt-logid": "log-json"},
            text="not-json",
        )

    with pytest.raises(
        FeishuBaseError,
        match=r"operation=records\.list invalid_response log_id=log-json",
    ):
        FeishuBaseClient(
            settings(tmp_path),
            httpx.MockTransport(handler),
            sleep=lambda _: None,
        ).list_inventory_records(metadata())

    assert attempts == 1
```

- [ ] **Step 2: Run the new tests and verify RED**

Run:

```powershell
& .\.venv\Scripts\python.exe -m pytest `
  tests/test_feishu_base.py `
  -k "permanent_business_error or invalid_json" -q `
  --basetemp "$env:TEMP\inventory-alert-base-$PID" `
  -p no:cacheprovider
```

Expected: FAIL because the constructor does not accept `sleep` and the current exception has no operation, code, or `log_id`.

- [ ] **Step 3: Add fixed operation naming and safe terminal errors**

Add imports and constants near the top of `app/feishu_base.py`:

```python
from collections.abc import Callable, Mapping
import logging

LOGGER = logging.getLogger("inventory_alert.feishu_base")
MAX_ATTEMPTS = 3
RETRY_DELAYS = (1.0, 2.0)
TRANSIENT_FEISHU_CODES = frozenset({99991400})
MAX_LOG_MESSAGE = 300
```

Replace the existing `Mapping` import rather than adding a duplicate.

Add this module helper above `FeishuBaseClient`:

```python
def _operation_name(method: str, path: str) -> str:
    if path.endswith("/records/batch_create"):
        return "records.batch_create"
    if path.endswith("/records/batch_update"):
        return "records.batch_update"
    if path.endswith("/records/batch_delete"):
        return "records.batch_delete"
    if path.endswith("/records"):
        return "records.list"
    if path.endswith("/workflows/list"):
        return "workflows.list"
    if path.endswith("/enable"):
        return "workflows.enable"
    if path.endswith("/workflows"):
        return "workflows.create"
    if "/fields/" in path:
        return "fields.update"
    if path.endswith("/fields"):
        return "fields.list"
    if path.endswith("/tables"):
        return "tables.list" if method == "GET" else "tables.create"
    if path.endswith("/base/v3/bases"):
        return "bases.create"
    if path.endswith("/drive/v1/files"):
        return "drive.files.list"
    return "base.request"


def _log_id(response: httpx.Response, payload: object = None) -> str:
    header_value = response.headers.get("x-tt-logid", "").strip()
    if header_value:
        return header_value
    if isinstance(payload, Mapping):
        error = payload.get("error")
        if isinstance(error, Mapping):
            value = error.get("log_id")
            if value:
                return str(value)
    return ""
```

Extend the constructor:

```python
    def __init__(
        self,
        settings: Settings,
        transport: httpx.BaseTransport | None = None,
        *,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._app_id = settings.feishu_app_id
        self._app_secret = settings.feishu_app_secret
        self._folder_token = settings.feishu_folder_token
        self._client = httpx.Client(transport=transport, timeout=15)
        self._sleep = sleep
        self._tenant_token: str | None = None
        self._tenant_token_expires_at = 0.0
```

Implement a first non-retrying version of `_request()` that reports fixed context:

```python
    def _request(self, method: str, path: str, **kwargs) -> dict:
        operation = _operation_name(method, path)
        try:
            response = self._client.request(
                method,
                f"{self._BASE_URL}{path}",
                headers={
                    "Authorization": f"Bearer {self._get_tenant_token()}"
                },
                **kwargs,
            )
        except FeishuBaseError:
            raise
        except httpx.HTTPError:
            raise FeishuBaseError(
                f"Feishu Base request failed: operation={operation}"
            ) from None

        log_id = _log_id(response)
        try:
            response.raise_for_status()
        except httpx.HTTPStatusError:
            suffix = f" log_id={log_id}" if log_id else ""
            raise FeishuBaseError(
                "Feishu Base request failed: "
                f"operation={operation} http_status={response.status_code}"
                f"{suffix}"
            ) from None
        try:
            payload = response.json()
        except ValueError:
            suffix = f" log_id={log_id}" if log_id else ""
            raise FeishuBaseError(
                f"Feishu Base request failed: operation={operation} "
                f"invalid_response{suffix}"
            ) from None
        if not isinstance(payload, dict) or payload.get("code") != 0:
            code = payload.get("code") if isinstance(payload, dict) else None
            log_id = _log_id(response, payload)
            suffix = f" log_id={log_id}" if log_id else ""
            raise FeishuBaseError(
                f"Feishu Base request rejected: operation={operation} "
                f"code={code}{suffix}"
            )
        return payload
```

- [ ] **Step 4: Run focused Base tests and verify GREEN**

Run:

```powershell
& .\.venv\Scripts\python.exe -m pytest `
  tests/test_feishu_base.py `
  -k "permanent_business_error or invalid_json or hides_credentials" -q `
  --basetemp "$env:TEMP\inventory-alert-base-$PID" `
  -p no:cacheprovider
```

Expected: selected tests pass and secrets remain absent from exception tracebacks.

- [ ] **Step 5: Commit safe error context**

```powershell
git add app/feishu_base.py tests/test_feishu_base.py
git commit -m "fix: expose safe Feishu Base error context"
```

---

### Task 3: Retry Only Explicitly Transient Base Failures

**Files:**
- Modify: `tests/test_feishu_base.py`
- Modify: `app/feishu_base.py:681-730`

**Interfaces:**
- Consumes: `MAX_ATTEMPTS = 3`, `RETRY_DELAYS = (1.0, 2.0)`.
- Consumes: `TRANSIENT_FEISHU_CODES = frozenset({99991400})`.
- Produces: `_is_transient_http_status(status: int) -> bool`.
- Produces: retry loop inside `FeishuBaseClient._request()`.

- [ ] **Step 1: Add failing business-code retry tests**

Append:

```python
def test_transient_business_error_retries_twice_then_succeeds(tmp_path):
    from app.feishu_base import FeishuBaseClient

    attempts = 0
    sleeps = []

    def handler(request):
        nonlocal attempts
        if request.url.path.endswith("/tenant_access_token/internal"):
            return token_response()
        attempts += 1
        if attempts < 3:
            return httpx.Response(
                200,
                headers={"x-tt-logid": f"log-{attempts}"},
                json={
                    "code": 99991400,
                    "msg": "request trigger frequency limit",
                },
            )
        return httpx.Response(
            200, json={"code": 0, "data": empty_record_page()}
        )

    records = FeishuBaseClient(
        settings(tmp_path),
        httpx.MockTransport(handler),
        sleep=sleeps.append,
    ).list_inventory_records(metadata())

    assert records == []
    assert attempts == 3
    assert sleeps == [1.0, 2.0]


def test_transient_business_error_reports_exhaustion(tmp_path):
    from app.feishu_base import FeishuBaseClient, FeishuBaseError

    attempts = 0
    sleeps = []

    def handler(request):
        nonlocal attempts
        if request.url.path.endswith("/tenant_access_token/internal"):
            return token_response()
        attempts += 1
        return httpx.Response(
            200,
            headers={"x-tt-logid": f"log-{attempts}"},
            json={
                "code": 99991400,
                "msg": "request trigger frequency limit",
            },
        )

    with pytest.raises(
        FeishuBaseError,
        match=(
            r"operation=records\.list code=99991400 "
            r"log_id=log-3 retries_exhausted"
        ),
    ):
        FeishuBaseClient(
            settings(tmp_path),
            httpx.MockTransport(handler),
            sleep=sleeps.append,
        ).list_inventory_records(metadata())

    assert attempts == 3
    assert sleeps == [1.0, 2.0]
```

- [ ] **Step 2: Run business retry tests and verify RED**

Run:

```powershell
& .\.venv\Scripts\python.exe -m pytest `
  tests/test_feishu_base.py `
  -k "transient_business_error" -q `
  --basetemp "$env:TEMP\inventory-alert-base-$PID" `
  -p no:cacheprovider
```

Expected: FAIL because `_request()` currently makes one attempt.

- [ ] **Step 3: Add failing HTTP and network classification tests**

Append:

```python
@pytest.mark.parametrize("status", [429, 500, 503])
def test_transient_http_status_retries(status, tmp_path):
    from app.feishu_base import FeishuBaseClient

    attempts = 0
    sleeps = []

    def handler(request):
        nonlocal attempts
        if request.url.path.endswith("/tenant_access_token/internal"):
            return token_response()
        attempts += 1
        if attempts == 1:
            return httpx.Response(
                status, headers={"x-tt-logid": "log-http"}
            )
        return httpx.Response(
            200, json={"code": 0, "data": empty_record_page()}
        )

    FeishuBaseClient(
        settings(tmp_path),
        httpx.MockTransport(handler),
        sleep=sleeps.append,
    ).list_inventory_records(metadata())

    assert attempts == 2
    assert sleeps == [1.0]


def test_http_400_is_not_retried(tmp_path):
    from app.feishu_base import FeishuBaseClient, FeishuBaseError

    attempts = 0

    def handler(request):
        nonlocal attempts
        if request.url.path.endswith("/tenant_access_token/internal"):
            return token_response()
        attempts += 1
        return httpx.Response(
            400, headers={"x-tt-logid": "log-400"}
        )

    with pytest.raises(
        FeishuBaseError,
        match=(
            r"operation=records\.list http_status=400 "
            r"log_id=log-400"
        ),
    ):
        FeishuBaseClient(
            settings(tmp_path),
            httpx.MockTransport(handler),
            sleep=lambda _: None,
        ).list_inventory_records(metadata())

    assert attempts == 1


def test_transient_network_error_retries(tmp_path):
    from app.feishu_base import FeishuBaseClient

    attempts = 0
    sleeps = []

    def handler(request):
        nonlocal attempts
        if request.url.path.endswith("/tenant_access_token/internal"):
            return token_response()
        attempts += 1
        if attempts == 1:
            raise httpx.ConnectError("temporary", request=request)
        return httpx.Response(
            200, json={"code": 0, "data": empty_record_page()}
        )

    FeishuBaseClient(
        settings(tmp_path),
        httpx.MockTransport(handler),
        sleep=sleeps.append,
    ).list_inventory_records(metadata())

    assert attempts == 2
    assert sleeps == [1.0]
```

- [ ] **Step 4: Run transport tests and verify RED**

Run:

```powershell
& .\.venv\Scripts\python.exe -m pytest `
  tests/test_feishu_base.py `
  -k "transient_http_status or http_400 or transient_network_error" -q `
  --basetemp "$env:TEMP\inventory-alert-base-$PID" `
  -p no:cacheprovider
```

Expected: transient HTTP and network cases fail because no retry loop exists; HTTP 400 already remains single-attempt.

- [ ] **Step 5: Implement the bounded retry loop**

Add:

```python
def _is_transient_http_status(status: int) -> bool:
    return status == 429 or 500 <= status <= 599
```

Replace `_request()` with:

```python
    def _request(self, method: str, path: str, **kwargs) -> dict:
        operation = _operation_name(method, path)
        transient_transport_errors = (
            httpx.ConnectError,
            httpx.ConnectTimeout,
            httpx.ReadError,
            httpx.ReadTimeout,
            httpx.WriteError,
            httpx.WriteTimeout,
            httpx.PoolTimeout,
        )
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                response = self._client.request(
                    method,
                    f"{self._BASE_URL}{path}",
                    headers={
                        "Authorization": (
                            f"Bearer {self._get_tenant_token()}"
                        )
                    },
                    **kwargs,
                )
            except FeishuBaseError:
                raise
            except transient_transport_errors:
                if attempt < MAX_ATTEMPTS:
                    LOGGER.warning(
                        "Transient Feishu Base failure: "
                        "operation=%s attempt=%d/%d "
                        "transport_error=true",
                        operation,
                        attempt,
                        MAX_ATTEMPTS,
                    )
                    self._sleep(RETRY_DELAYS[attempt - 1])
                    continue
                raise FeishuBaseError(
                    "Feishu Base request failed: "
                    f"operation={operation} transport_error "
                    "retries_exhausted"
                ) from None
            except httpx.HTTPError:
                raise FeishuBaseError(
                    "Feishu Base request failed: "
                    f"operation={operation} transport_error"
                ) from None

            log_id = _log_id(response)
            http_status = response.status_code
            if http_status >= 400:
                retryable = _is_transient_http_status(http_status)
                if retryable and attempt < MAX_ATTEMPTS:
                    LOGGER.warning(
                        "Transient Feishu Base failure: "
                        "operation=%s attempt=%d/%d "
                        "http_status=%d log_id=%s",
                        operation,
                        attempt,
                        MAX_ATTEMPTS,
                        http_status,
                        log_id,
                    )
                    self._sleep(RETRY_DELAYS[attempt - 1])
                    continue
                suffix = f" log_id={log_id}" if log_id else ""
                exhausted = (
                    " retries_exhausted" if retryable else ""
                )
                raise FeishuBaseError(
                    "Feishu Base request failed: "
                    f"operation={operation} "
                    f"http_status={http_status}{suffix}{exhausted}"
                )

            try:
                payload = response.json()
            except ValueError:
                suffix = f" log_id={log_id}" if log_id else ""
                raise FeishuBaseError(
                    "Feishu Base request failed: "
                    f"operation={operation} invalid_response{suffix}"
                ) from None

            if not isinstance(payload, dict) or payload.get("code") != 0:
                code = (
                    payload.get("code")
                    if isinstance(payload, dict)
                    else None
                )
                log_id = _log_id(response, payload)
                retryable = code in TRANSIENT_FEISHU_CODES
                if retryable and attempt < MAX_ATTEMPTS:
                    LOGGER.warning(
                        "Transient Feishu Base failure: "
                        "operation=%s attempt=%d/%d "
                        "code=%s log_id=%s",
                        operation,
                        attempt,
                        MAX_ATTEMPTS,
                        code,
                        log_id,
                    )
                    self._sleep(RETRY_DELAYS[attempt - 1])
                    continue
                suffix = f" log_id={log_id}" if log_id else ""
                exhausted = (
                    " retries_exhausted" if retryable else ""
                )
                raise FeishuBaseError(
                    "Feishu Base request rejected: "
                    f"operation={operation} code={code}"
                    f"{suffix}{exhausted}"
                )
            return payload

        raise AssertionError("unreachable")
```

The retry warning intentionally omits the Feishu `msg` in this task. Task 4 adds the message only after redaction exists. Do not sleep after the third attempt. Unknown business codes, HTTP 400–499 except 429, and invalid JSON use the immediate-failure paths above.

- [ ] **Step 6: Run all Base tests and verify GREEN**

Run:

```powershell
& .\.venv\Scripts\python.exe -m pytest `
  tests/test_feishu_base.py -q `
  --basetemp "$env:TEMP\inventory-alert-base-$PID" `
  -p no:cacheprovider
```

Expected: all Base tests pass without warnings for successful first-attempt requests.

- [ ] **Step 7: Commit bounded retries**

```powershell
git add app/feishu_base.py tests/test_feishu_base.py
git commit -m "fix: retry transient Feishu Base failures"
```

---

### Task 4: Redact Diagnostic Messages and Complete Regression Verification

**Files:**
- Modify: `tests/test_feishu_base.py`
- Modify: `app/feishu_base.py`

**Interfaces:**
- Produces: `FeishuBaseClient._safe_message(message: object, path: str, kwargs: dict) -> str`.
- Preserves: safe exception format from Tasks 2–3.

- [ ] **Step 1: Add a failing log-redaction test**

Append:

```python
def test_retry_logs_redact_credentials_resources_and_body_values(
    tmp_path, caplog,
):
    from app.feishu_base import FeishuBaseClient, FeishuBaseError

    plan = InventorySyncPlan(
        (),
        (("private-record-id", {"备注": "private-data"}),),
        (),
    )

    def handler(request):
        if request.url.path.endswith("/tenant_access_token/internal"):
            return token_response()
        return httpx.Response(
            200,
            headers={"x-tt-logid": "safe-log-id"},
            json={
                "code": 99991400,
                "msg": (
                    "request trigger frequency limit: "
                    "id app-secret folder-token private-base-token "
                    "tbl-one private-record-id private-data"
                ),
            },
        )

    caplog.set_level(logging.WARNING, logger="inventory_alert.feishu_base")
    with pytest.raises(FeishuBaseError) as error:
        FeishuBaseClient(
            settings(tmp_path),
            httpx.MockTransport(handler),
            sleep=lambda _: None,
        ).apply_inventory_sync(metadata(), plan)

    rendered = str(error.value) + caplog.text
    assert "operation=records.batch_update" in rendered
    assert "code=99991400" in rendered
    assert "safe-log-id" in rendered
    assert "request trigger frequency limit" in rendered
    for secret in (
        "app-secret",
        "folder-token",
        "private-base-token",
        "tbl-one",
        "private-record-id",
        "private-data",
    ):
        assert secret not in rendered
```

- [ ] **Step 2: Run the redaction test and verify RED**

Run:

```powershell
& .\.venv\Scripts\python.exe -m pytest `
  tests/test_feishu_base.py `
  -k "retry_logs_redact" -q `
  --basetemp "$env:TEMP\inventory-alert-base-$PID" `
  -p no:cacheprovider
```

Expected: FAIL because the warning does not yet contain the safely redacted Feishu `msg`.

- [ ] **Step 3: Implement message redaction**

Add a recursive collector:

```python
def _payload_strings(value: object) -> set[str]:
    if isinstance(value, str):
        return {value} if len(value) >= 4 else set()
    if isinstance(value, Mapping):
        result: set[str] = set()
        for key, item in value.items():
            result.update(_payload_strings(key))
            result.update(_payload_strings(item))
        return result
    if isinstance(value, (list, tuple)):
        result = set()
        for item in value:
            result.update(_payload_strings(item))
        return result
    return set()
```

Add the client method:

```python
    def _safe_message(
        self, message: object, path: str, kwargs: dict
    ) -> str:
        rendered = str(message or "")
        secrets = {
            self._app_id,
            self._app_secret,
            self._folder_token,
            *(
                segment
                for segment in path.split("/")
                if len(segment) >= 4
            ),
            *_payload_strings(kwargs.get("json")),
            *_payload_strings(kwargs.get("params")),
        }
        for secret in sorted(
            (value for value in secrets if value),
            key=len,
            reverse=True,
        ):
            rendered = rendered.replace(secret, "[REDACTED]")
        return rendered[:MAX_LOG_MESSAGE]
```

In the retryable business-code branch, compute:

```python
                safe_message = self._safe_message(
                    payload.get("msg") if isinstance(payload, dict) else "",
                    path,
                    kwargs,
                )
```

Replace that branch's warning with:

```python
                    LOGGER.warning(
                        "Transient Feishu Base failure: "
                        "operation=%s attempt=%d/%d "
                        "code=%s msg=%s log_id=%s",
                        operation,
                        attempt,
                        MAX_ATTEMPTS,
                        code,
                        safe_message,
                        log_id,
                    )
```

Before raising a terminal business-code error, log:

```python
                LOGGER.error(
                    "Feishu Base request rejected: "
                    "operation=%s code=%s msg=%s log_id=%s "
                    "retries_exhausted=%s",
                    operation,
                    code,
                    safe_message,
                    log_id,
                    retryable,
                )
```

Never add `safe_message` to `FeishuBaseError`; the exception remains limited to operation, status/code, and `log_id`.

- [ ] **Step 4: Run Base and sync tests**

Run:

```powershell
& .\.venv\Scripts\python.exe -m pytest `
  tests/test_feishu_base.py tests/test_inventory_sync.py -q `
  --basetemp "$env:TEMP\inventory-alert-focused-$PID" `
  -p no:cacheprovider
```

Expected: all focused tests pass.

- [ ] **Step 5: Run the complete test suite**

Run:

```powershell
& .\.venv\Scripts\python.exe -m pytest -q `
  --basetemp "$env:TEMP\inventory-alert-full-$PID" `
  -p no:cacheprovider
```

Expected: the complete suite passes with zero failures.

- [ ] **Step 6: Inspect the final change set**

Run:

```powershell
git diff --check
git status --short
git diff -- app/feishu_base.py app/inventory_sync.py `
  tests/test_feishu_base.py tests/test_inventory_sync.py
```

Expected:

- `git diff --check` exits zero.
- Only the four implementation/test files are part of this repair.
- The pre-existing `README.md` modification remains unstaged and unchanged.
- No credential, Base resource ID, or live response data appears in the diff.

- [ ] **Step 7: Commit final redaction and verification changes**

```powershell
git add app/feishu_base.py tests/test_feishu_base.py
git commit -m "fix: redact Feishu Base retry diagnostics"
```
