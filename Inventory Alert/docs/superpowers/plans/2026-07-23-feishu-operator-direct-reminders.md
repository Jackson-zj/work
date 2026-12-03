# Feishu Operator Direct Reminders Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Keep the existing Feishu group summary and additionally send each operator one application direct message containing that operator's post-sync pending inventory-alert count and the Base URL.

**Architecture:** After the Base sync, read the final Base records again and pass them through a pure counter keyed by operator `open_id`. Extend the existing `FeishuNotifier` with tenant-token-authenticated application messaging, then let `app.main.run` apply the optional operator-name test filter and send direct messages in stable order.

**Tech Stack:** Python 3.11+, `httpx`, `pytest`, `python-dotenv`, Feishu tenant access token API, Feishu IM v1 message API.

## Global Constraints

- Keep the existing group summary sent through `FEISHU_WEBHOOK_URL`.
- Count only records whose `处理状态` is exactly `待处理`.
- Count records by the single user `open_id` stored in the `运营` field.
- Do not direct-message operators whose pending count is zero.
- `FEISHU_NOTIFICATION_TEST_OPERATOR=董婧` limits real direct messages to 董婧; an empty value enables all qualifying operators.
- Never hardcode `董婧` in production logic.
- Automatic tests must use simulated HTTP transports and must never contact real Feishu services.
- A second Base read, group-summary failure, malformed pending-record operator, authentication failure, or direct-message failure follows the existing task-failure path.
- Stop direct-message delivery at the first failed recipient.
- Do not expose App Secret, access token, Webhook URL, raw response bodies, or user details in errors or logs.

---

### Task 1: Optional Test-Recipient Configuration

**Files:**
- Modify: `app/config.py`
- Modify: `tests/test_config.py`

**Interfaces:**
- Consumes: environment variable `FEISHU_NOTIFICATION_TEST_OPERATOR`.
- Produces: `Settings.feishu_notification_test_operator: str`, defaulting to `""`.

- [ ] **Step 1: Write failing configuration tests**

Add to `tests/test_config.py`:

```python
def test_settings_loads_optional_notification_test_operator(
    monkeypatch: pytest.MonkeyPatch, valid_env: None
) -> None:
    from app.config import Settings

    monkeypatch.setenv("FEISHU_NOTIFICATION_TEST_OPERATOR", "  董婧  ")

    assert Settings.from_env().feishu_notification_test_operator == "董婧"


def test_notification_test_operator_defaults_to_empty(
    monkeypatch: pytest.MonkeyPatch, valid_env: None
) -> None:
    from app.config import Settings

    monkeypatch.delenv("FEISHU_NOTIFICATION_TEST_OPERATOR", raising=False)

    assert Settings.from_env().feishu_notification_test_operator == ""
```

- [ ] **Step 2: Run the new tests and verify RED**

Run:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_config.py::test_settings_loads_optional_notification_test_operator tests/test_config.py::test_notification_test_operator_defaults_to_empty -v
```

Expected: both tests fail because `Settings` has no `feishu_notification_test_operator` attribute.

- [ ] **Step 3: Add the minimal setting**

Add the final defaulted field in `Settings`:

```python
    feishu_notification_test_operator: str = ""
```

Add this keyword to `Settings.from_env()`:

```python
            feishu_notification_test_operator=os.getenv(
                "FEISHU_NOTIFICATION_TEST_OPERATOR", ""
            ).strip(),
```

Do not add the optional variable to the `required` tuple.

- [ ] **Step 4: Run the configuration tests and verify GREEN**

Run:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_config.py -v
```

Expected: all configuration tests pass.

- [ ] **Step 5: Commit the configuration increment**

```powershell
git add app/config.py tests/test_config.py
git commit -m "feat: add notification test recipient setting"
```

### Task 2: Pure Pending-Alert Counter

**Files:**
- Create: `app/pending_alerts.py`
- Create: `tests/test_pending_alerts.py`

**Interfaces:**
- Consumes: `list[app.inventory_sync.RemoteAlertRecord]`.
- Produces: `count_pending_by_operator(records: list[RemoteAlertRecord]) -> dict[str, int]`.
- Produces: `PendingAlertRecordError(ValueError)` for malformed `运营` cells on pending records.

- [ ] **Step 1: Write failing happy-path tests**

Create `tests/test_pending_alerts.py`:

```python
import pytest

from app.inventory_sync import RemoteAlertRecord


def record(record_id, status, operators):
    return RemoteAlertRecord(record_id, {
        "处理状态": status,
        "运营": operators,
    })


def test_counts_only_pending_records_by_operator_open_id():
    from app.pending_alerts import count_pending_by_operator

    records = [
        record("1", "待处理", [{"id": "ou-b"}]),
        record("2", "待处理", [{"id": "ou-a"}]),
        record("3", "待处理", [{"id": "ou-b"}]),
        record("4", "已完成", [{"id": "ou-a"}]),
    ]

    assert count_pending_by_operator(records) == {
        "ou-a": 1,
        "ou-b": 2,
    }


def test_returns_empty_when_no_record_is_pending():
    from app.pending_alerts import count_pending_by_operator

    records = [record("1", "已完成", None)]

    assert count_pending_by_operator(records) == {}
```

- [ ] **Step 2: Run the happy-path tests and verify RED**

Run:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_pending_alerts.py -v
```

Expected: collection fails with `ModuleNotFoundError: No module named 'app.pending_alerts'`.

- [ ] **Step 3: Implement the minimal counter**

Create `app/pending_alerts.py`:

```python
from __future__ import annotations

from collections.abc import Mapping, Sequence

from app.inventory_sync import RemoteAlertRecord


class PendingAlertRecordError(ValueError):
    """Raised when a pending Base record has no single valid operator."""


def count_pending_by_operator(
    records: list[RemoteAlertRecord],
) -> dict[str, int]:
    counts: dict[str, int] = {}
    for record in records:
        if record.fields.get("处理状态") != "待处理":
            continue
        operators = record.fields.get("运营")
        if (
            not isinstance(operators, Sequence)
            or isinstance(operators, (str, bytes, bytearray))
            or len(operators) != 1
            or not isinstance(operators[0], Mapping)
        ):
            raise PendingAlertRecordError(
                f"pending record {record.record_id} has no single operator"
            )
        raw_open_id = operators[0].get("id")
        if not isinstance(raw_open_id, str) or not raw_open_id.strip():
            raise PendingAlertRecordError(
                f"pending record {record.record_id} has no valid operator"
            )
        open_id = raw_open_id.strip()
        counts[open_id] = counts.get(open_id, 0) + 1
    return dict(sorted(counts.items()))
```

- [ ] **Step 4: Run the counter tests and verify GREEN**

Run:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_pending_alerts.py -v
```

Expected: 2 tests pass.

- [ ] **Step 5: Add malformed-operator tests**

Append to `tests/test_pending_alerts.py`:

```python
@pytest.mark.parametrize(
    "operators",
    [
        None,
        [],
        [{"id": "ou-a"}, {"id": "ou-b"}],
        [{}],
        [{"id": ""}],
        "ou-a",
    ],
)
def test_pending_record_requires_one_valid_operator(operators):
    from app.pending_alerts import (
        PendingAlertRecordError,
        count_pending_by_operator,
    )

    with pytest.raises(PendingAlertRecordError, match="pending record rec"):
        count_pending_by_operator([
            record("rec", "待处理", operators),
        ])


def test_completed_record_does_not_require_an_operator():
    from app.pending_alerts import count_pending_by_operator

    assert count_pending_by_operator([
        record("rec", "已完成", None),
    ]) == {}
```

- [ ] **Step 6: Run all counter tests**

Run:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_pending_alerts.py -v
```

Expected: all tests pass.

- [ ] **Step 7: Commit the pure counter**

```powershell
git add app/pending_alerts.py tests/test_pending_alerts.py
git commit -m "feat: count pending alerts by operator"
```

### Task 3: Feishu Application Direct Messaging

**Files:**
- Modify: `app/notifier.py`
- Modify: `tests/test_notifier.py`

**Interfaces:**
- Consumes: `Settings.feishu_app_id`, `Settings.feishu_app_secret`, operator `open_id`, positive pending count, and Base URL.
- Produces: `format_pending_inventory_message(count: int, url: str) -> str`.
- Produces: `FeishuNotifier.send_pending_inventory(open_id: str, count: int, url: str) -> None`.
- Reuses: `NotificationError`.

- [ ] **Step 1: Write a failing message-format test**

Add to `tests/test_notifier.py`:

```python
def test_pending_inventory_message_contains_personal_count_and_base_link():
    from app.notifier import format_pending_inventory_message

    text = format_pending_inventory_message(
        3, "https://example.test/base"
    )

    assert "3 条待处理的库存预警" in text
    assert "https://example.test/base" in text
```

- [ ] **Step 2: Run the format test and verify RED**

Run:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_notifier.py::test_pending_inventory_message_contains_personal_count_and_base_link -v
```

Expected: fail because `format_pending_inventory_message` is not defined.

- [ ] **Step 3: Implement the formatter**

Add to `app/notifier.py`:

```python
def format_pending_inventory_message(count: int, url: str) -> str:
    if count <= 0:
        raise ValueError("pending count must be positive")
    return (
        f"你有 {count} 条待处理的库存预警，请及时处理：\n"
        f"{url}"
    )
```

- [ ] **Step 4: Verify the formatter is GREEN**

Run:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_notifier.py::test_pending_inventory_message_contains_personal_count_and_base_link -v
```

Expected: pass.

- [ ] **Step 5: Write failing direct-message API tests**

Add import `json`, then append:

```python
def direct_settings():
    return Settings(
        "https://example.test",
        1536,
        "client",
        "client-secret",
        "https://example.test/hook",
        feishu_app_id="app-id",
        feishu_app_secret="app-secret",
    )


def test_sends_application_message_to_open_id_and_reuses_token(
    monkeypatch,
):
    from app.notifier import FeishuNotifier

    requests = []
    monkeypatch.setattr(
        "app.notifier.time.monotonic", lambda: 100.0
    )

    def handler(request):
        requests.append(request)
        if request.url.path.endswith(
            "/auth/v3/tenant_access_token/internal"
        ):
            return httpx.Response(200, json={
                "code": 0,
                "tenant_access_token": "tenant-token",
                "expire": 7200,
            })
        return httpx.Response(200, json={"code": 0})

    notifier = FeishuNotifier(
        direct_settings(), transport=httpx.MockTransport(handler)
    )

    notifier.send_pending_inventory(
        "ou-dong", 2, "https://example.test/base"
    )
    notifier.send_pending_inventory(
        "ou-dong", 1, "https://example.test/base"
    )

    auth_requests = [
        request for request in requests
        if request.url.path.endswith(
            "/auth/v3/tenant_access_token/internal"
        )
    ]
    message_requests = [
        request for request in requests
        if request.url.path.endswith("/im/v1/messages")
    ]
    assert len(auth_requests) == 1
    assert len(message_requests) == 2
    assert notifier._tenant_token_expires_at == 7240.0
    assert message_requests[0].url.params["receive_id_type"] == "open_id"
    assert message_requests[0].headers["Authorization"] == (
        "Bearer tenant-token"
    )
    body = json.loads(message_requests[0].content)
    assert body["receive_id"] == "ou-dong"
    assert body["msg_type"] == "text"
    content = json.loads(body["content"])
    assert "2 条待处理的库存预警" in content["text"]
    assert "https://example.test/base" in content["text"]
```

- [ ] **Step 6: Run the API test and verify RED**

Run:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_notifier.py::test_sends_application_message_to_open_id_and_reuses_token -v
```

Expected: fail because `FeishuNotifier.send_pending_inventory` is not defined.

- [ ] **Step 7: Implement tenant-token authentication and direct messaging**

Add imports to `app/notifier.py`:

```python
import json
import time
```

Extend `FeishuNotifier`:

```python
class FeishuNotifier:
    _BASE_URL = "https://open.feishu.cn/open-apis"

    def __init__(
        self,
        settings: Settings,
        transport: httpx.BaseTransport | None = None,
    ):
        self._webhook = settings.feishu_webhook_url
        self._app_id = settings.feishu_app_id
        self._app_secret = settings.feishu_app_secret
        self._client = httpx.Client(transport=transport, timeout=15)
        self._tenant_token: str | None = None
        self._tenant_token_expires_at = 0.0

    def _get_tenant_token(self) -> str:
        now = time.monotonic()
        if self._tenant_token and now < self._tenant_token_expires_at:
            return self._tenant_token
        try:
            response = self._client.post(
                f"{self._BASE_URL}/auth/v3/"
                "tenant_access_token/internal",
                json={
                    "app_id": self._app_id,
                    "app_secret": self._app_secret,
                },
            )
            payload = response.json()
            if (
                not response.is_success
                or not isinstance(payload, dict)
                or payload.get("code") != 0
            ):
                raise NotificationError(
                    "Feishu authentication was rejected "
                    f"(HTTP {response.status_code}, "
                    f"code {payload.get('code', 'unknown')})"
                )
            token = str(payload["tenant_access_token"])
            expires_in = int(payload.get("expire", 7200))
        except NotificationError:
            raise
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            raise NotificationError(
                "Feishu authentication failed"
            ) from None
        self._tenant_token = token
        self._tenant_token_expires_at = (
            now + max(0, expires_in - 60)
        )
        return token

    def send_pending_inventory(
        self, open_id: str, count: int, url: str
    ) -> None:
        message = format_pending_inventory_message(count, url)
        try:
            response = self._client.post(
                f"{self._BASE_URL}/im/v1/messages",
                params={"receive_id_type": "open_id"},
                headers={
                    "Authorization": (
                        f"Bearer {self._get_tenant_token()}"
                    )
                },
                json={
                    "receive_id": open_id,
                    "msg_type": "text",
                    "content": json.dumps(
                        {"text": message}, ensure_ascii=False
                    ),
                },
            )
            payload = response.json()
        except NotificationError:
            raise
        except (httpx.HTTPError, ValueError):
            raise NotificationError(
                "Feishu direct message failed"
            ) from None
        if (
            not response.is_success
            or not isinstance(payload, dict)
            or payload.get("code") != 0
        ):
            raise NotificationError(
                "Feishu direct message was rejected "
                f"(HTTP {response.status_code}, "
                f"code {payload.get('code', 'unknown')})"
            )
```

Keep `send_text`, `send_inventory_summary`, `send_issue`, and `send_task_failure` unchanged.

- [ ] **Step 8: Run notifier tests and verify GREEN**

Run:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_notifier.py -v
```

Expected: all notifier tests pass.

- [ ] **Step 9: Add sanitized failure tests**

Append to `tests/test_notifier.py`:

```python
@pytest.mark.parametrize("failure_stage", ["auth", "message"])
def test_direct_message_failure_does_not_expose_secrets(failure_stage):
    from app.notifier import FeishuNotifier, NotificationError

    settings = direct_settings()

    def handler(request):
        if request.url.path.endswith(
            "/auth/v3/tenant_access_token/internal"
        ):
            if failure_stage == "auth":
                return httpx.Response(
                    403, json={"code": 999, "raw": "app-secret"}
                )
            return httpx.Response(200, json={
                "code": 0,
                "tenant_access_token": "tenant-secret-token",
                "expire": 7200,
            })
        return httpx.Response(
            400, json={"code": 888, "raw": "tenant-secret-token"}
        )

    notifier = FeishuNotifier(
        settings, transport=httpx.MockTransport(handler)
    )

    with pytest.raises(NotificationError) as error:
        notifier.send_pending_inventory(
            "ou-dong", 1, "https://example.test/base"
        )

    rendered = "".join(traceback.format_exception(error.value))
    assert "app-secret" not in rendered
    assert "tenant-secret-token" not in rendered
    assert "ou-dong" not in rendered
```

- [ ] **Step 10: Run all notifier tests**

Run:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_notifier.py -v
```

Expected: all tests pass without warnings.

- [ ] **Step 11: Commit direct messaging**

```powershell
git add app/notifier.py tests/test_notifier.py
git commit -m "feat: send Feishu operator direct reminders"
```

### Task 4: Post-Sync Counting and Main-Flow Delivery

**Files:**
- Modify: `app/main.py`
- Modify: `tests/test_main.py`

**Interfaces:**
- Consumes: `count_pending_by_operator(final_records)`.
- Consumes: `Settings.feishu_notification_test_operator`.
- Consumes: `FeishuNotifier.send_pending_inventory(open_id, count, url)`.
- Preserves: `FeishuNotifier.send_inventory_summary(total_shortages, url)`.
- Produces: `RunSummary.notifications_sent` including successful group and direct messages.

- [ ] **Step 1: Extend main-test fakes for the second Base read and direct messages**

In `tests/test_main.py`, extend `Notifier`:

```python
class Notifier:
    def __init__(self, fail_direct_for=None, fail_summary=False):
        self.inventory = []
        self.summaries = []
        self.pending = []
        self.issues = []
        self.task_failures = []
        self.fail_direct_for = fail_direct_for
        self.fail_summary = fail_summary

    def send_inventory(self, value, action):
        self.inventory.append(action)

    def send_inventory_summary(self, count, url):
        if self.fail_summary:
            raise RuntimeError("summary unavailable")
        self.summaries.append((count, url))

    def send_pending_inventory(self, open_id, count, url):
        if open_id == self.fail_direct_for:
            raise RuntimeError("direct unavailable")
        self.pending.append((open_id, count, url))

    def send_issue(self, issue, action):
        self.issues.append(action)

    def send_task_failure(self, message):
        self.task_failures.append(message)
```

Extend `BaseClient` without mutating production behavior:

```python
class BaseClient:
    def __init__(
        self, remote=(), fail_apply=False, final_remote=None,
        fail_final_read=False,
    ):
        self.remote = list(remote)
        self.final_remote = list(
            remote if final_remote is None else final_remote
        )
        self.fail_apply = fail_apply
        self.fail_final_read = fail_final_read
        self.calls = []
        self.plans = []
        self.synced = False

    def ensure_inventory_base(
        self, metadata, current_month, next_month
    ):
        from app.state_store import BaseMetadata

        self.synced = False
        self.calls.append("ensure")
        return BaseMetadata(
            "base", "table", "https://example.test/base", (), (
                ("complete", "wkf1"), ("reopen", "wkf2"),
            ),
        )

    def list_inventory_records(self, metadata):
        self.calls.append("list")
        if self.synced:
            if self.fail_final_read:
                raise RuntimeError("final Base read unavailable")
            return self.final_remote
        return self.remote

    def apply_inventory_sync(self, metadata, plan):
        self.calls.append("apply")
        self.plans.append(plan)
        if self.fail_apply:
            raise RuntimeError("base unavailable")
        self.synced = True
```

Update assertions that explicitly inspect Base call order from:

```python
["ensure", "list", "apply"]
```

to:

```python
["ensure", "list", "apply", "list"]
```

Do not change failure-path assertions where `apply` or an earlier step fails, because no final read occurs there.

- [ ] **Step 2: Write a failing integration test for group plus personal summary**

Append to `tests/test_main.py`:

```python
def test_run_keeps_group_summary_and_sends_post_sync_pending_count(
    tmp_path,
):
    from app.inventory_sync import RemoteAlertRecord

    config = settings(tmp_path)
    notifier = Notifier()
    base = BaseClient(final_remote=[
        RemoteAlertRecord("one", {
            "ASIN": KEY.asin,
            "处理状态": "待处理",
            "运营": [{"id": "ou-shentao"}],
        }),
        RemoteAlertRecord("done", {
            "ASIN": "DONE",
            "处理状态": "已完成",
            "运营": [{"id": "ou-shentao"}],
        }),
    ])

    summary = run_job(
        config, NOW, Reader(), Saihe(), notifier,
        StateStore(config.state_db_path), base,
    )

    assert summary.succeeded is True
    assert summary.notifications_sent == 2
    assert notifier.summaries == [
        (1, "https://example.test/base")
    ]
    assert notifier.pending == [
        ("ou-shentao", 1, "https://example.test/base")
    ]
    assert base.calls == ["ensure", "list", "apply", "list"]
```

- [ ] **Step 3: Run the integration test and verify RED**

Run:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_main.py::test_run_keeps_group_summary_and_sends_post_sync_pending_count -v
```

Expected: fail because `run` performs no final read and sends no direct message.

- [ ] **Step 4: Implement the post-sync delivery flow**

Add to `app/main.py`:

```python
from app.pending_alerts import count_pending_by_operator
```

Immediately after Base sync, metadata persistence, and existing shortage-state maintenance, but before `send_inventory_summary`, add:

```python
        final_records = base_client.list_inventory_records(metadata)
        pending_counts = count_pending_by_operator(final_records)
        test_operator = (
            settings.feishu_notification_test_operator.strip()
        )
        if test_operator:
            test_open_id = operator_ids.get(test_operator)
            if test_open_id is None:
                LOGGER.warning(
                    "Configured notification test operator is not "
                    "present in this run"
                )
                pending_counts = {}
            else:
                count = pending_counts.get(test_open_id, 0)
                pending_counts = (
                    {test_open_id: count} if count > 0 else {}
                )

        notifier.send_inventory_summary(len(shortages), metadata.url)
        sent += 1
        for open_id in sorted(pending_counts):
            notifier.send_pending_inventory(
                open_id, pending_counts[open_id], metadata.url
            )
            sent += 1
```

Replace the former standalone group-summary block so it is not sent twice.

- [ ] **Step 5: Run the integration test and verify GREEN**

Run:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_main.py::test_run_keeps_group_summary_and_sends_post_sync_pending_count -v
```

Expected: pass.

- [ ] **Step 6: Add test-recipient and zero-recipient tests**

Add `from dataclasses import replace` to `tests/test_main.py`, then append:

```python
def test_notification_test_operator_limits_direct_recipient(tmp_path):
    from app.inventory_sync import RemoteAlertRecord

    class DongReader(Reader):
        def load_sales_plan(self, path):
            plans, issues = super().load_sales_plan(path)
            plan = plans[0]
            return [SalesPlan(
                plan.key,
                "董婧",
                plan.product_name,
                plan.monthly_targets,
                plan.source_rows,
            )], issues

    config = replace(
        settings(tmp_path),
        feishu_notification_test_operator="董婧",
    )
    notifier = Notifier()
    base = BaseClient(final_remote=[
        RemoteAlertRecord("dong", {
            "处理状态": "待处理",
            "运营": [{"id": "ou-dong"}],
        }),
        RemoteAlertRecord("other", {
            "处理状态": "待处理",
            "运营": [{"id": "ou-other"}],
        }),
    ])
    directory = DirectoryClient({"董婧": "ou-dong"})

    summary = run_job(
        config, NOW, DongReader(), Saihe(), notifier,
        StateStore(config.state_db_path), base, directory,
    )

    assert summary.succeeded is True
    assert notifier.pending == [
        ("ou-dong", 1, "https://example.test/base")
    ]


def test_missing_notification_test_operator_skips_direct_messages(
    tmp_path,
):
    from app.inventory_sync import RemoteAlertRecord

    config = replace(
        settings(tmp_path),
        feishu_notification_test_operator="董婧",
    )
    notifier = Notifier()
    base = BaseClient(final_remote=[
        RemoteAlertRecord("other", {
            "处理状态": "待处理",
            "运营": [{"id": "ou-other"}],
        }),
    ])

    summary = run_job(
        config, NOW, Reader(), Saihe(), notifier,
        StateStore(config.state_db_path), base,
    )

    assert summary.succeeded is True
    assert notifier.summaries == [
        (1, "https://example.test/base")
    ]
    assert notifier.pending == []
```

The first test's directory fake intentionally maps the configured name to `ou-dong`; production logic filters by the resolved `open_id`, not by a hardcoded name.

- [ ] **Step 7: Run the filter tests**

Run:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_main.py -k "notification_test_operator" -v
```

Expected: both tests pass.

- [ ] **Step 8: Add failure-order tests**

Append to `tests/test_main.py`:

```python
def test_final_base_read_failure_sends_no_success_notification(
    tmp_path,
):
    config = settings(tmp_path)
    notifier = Notifier()
    base = BaseClient(fail_final_read=True)

    summary = run_job(
        config, NOW, Reader(), Saihe(), notifier,
        StateStore(config.state_db_path), base,
    )

    assert summary.succeeded is False
    assert notifier.summaries == []
    assert notifier.pending == []
    assert len(notifier.task_failures) == 1


def test_group_summary_failure_sends_no_direct_messages(tmp_path):
    from app.inventory_sync import RemoteAlertRecord

    config = settings(tmp_path)
    notifier = Notifier(fail_summary=True)
    base = BaseClient(final_remote=[
        RemoteAlertRecord("a", {
            "处理状态": "待处理",
            "运营": [{"id": "ou-a"}],
        }),
    ])

    summary = run_job(
        config, NOW, Reader(), Saihe(), notifier,
        StateStore(config.state_db_path), base,
    )

    assert summary.succeeded is False
    assert notifier.summaries == []
    assert notifier.pending == []
    assert len(notifier.task_failures) == 1


def test_direct_failure_stops_later_recipients_and_reports_failure(
    tmp_path,
):
    from app.inventory_sync import RemoteAlertRecord

    config = settings(tmp_path)
    notifier = Notifier(fail_direct_for="ou-a")
    base = BaseClient(final_remote=[
        RemoteAlertRecord("a", {
            "处理状态": "待处理",
            "运营": [{"id": "ou-a"}],
        }),
        RemoteAlertRecord("b", {
            "处理状态": "待处理",
            "运营": [{"id": "ou-b"}],
        }),
    ])

    summary = run_job(
        config, NOW, Reader(), Saihe(), notifier,
        StateStore(config.state_db_path), base,
    )

    assert summary.succeeded is False
    assert notifier.summaries == [
        (1, "https://example.test/base")
    ]
    assert notifier.pending == []
    assert len(notifier.task_failures) == 1
```

- [ ] **Step 9: Run main-flow tests and fix only expectation drift**

Run:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_main.py -v
```

Expected: all tests pass. Update only existing explicit Base call-order assertions to include the successful final `list`; do not weaken notification or failure assertions.

- [ ] **Step 10: Commit the orchestration increment**

```powershell
git add app/main.py tests/test_main.py
git commit -m "feat: notify operators of pending inventory alerts"
```

### Task 5: Operator Documentation and Full Verification

**Files:**
- Modify: `.env.example`
- Modify: `README.md`

**Interfaces:**
- Documents: `FEISHU_NOTIFICATION_TEST_OPERATOR`.
- Documents: Feishu application messaging permission and app availability requirements.
- Documents: safe 董婧-only pilot and production cutover.

- [ ] **Step 1: Add the optional environment setting**

Add after the existing Feishu settings in `.env.example`:

```dotenv
FEISHU_NOTIFICATION_TEST_OPERATOR=
```

- [ ] **Step 2: Update README behavior and setup guidance**

Update the opening behavior description to state:

```markdown
Base 同步成功后，任务继续在群内发送库存预警总数和固定链接，并通过飞书自建应用分别私聊仍有待处理记录的运营人员。每位运营只收到本人名下“处理状态”为“待处理”的记录数；数量为零时不发送私聊。
```

Add setup guidance:

```markdown
飞书自建应用还需要以应用身份向用户发送消息的权限，已发布版本和应用可用范围必须覆盖全部运营人员。

真实联调时可临时设置 `FEISHU_NOTIFICATION_TEST_OPERATOR=董婧`，此时群汇总保持不变，但运营私聊只会发送给董婧。正式启用全量私聊前必须清空该变量。自动化测试使用模拟 HTTP，不会发送真实飞书消息。
```

Add pilot checks:

```markdown
- 测试配置为董婧时，只有董婧收到私聊，消息数量等于 Base 中董婧名下的“待处理”记录数。
- 清空测试配置后，每位有待处理记录的运营各收到一条私聊；零条待处理的运营不收到私聊。
```

- [ ] **Step 3: Run focused tests**

Run:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_config.py tests/test_pending_alerts.py tests/test_notifier.py tests/test_main.py -v --basetemp "$env:TEMP\inventory-alert-pytest-$PID" -p no:cacheprovider
```

Expected: all focused tests pass with no errors or warnings.

- [ ] **Step 4: Run the full suite**

Run:

```powershell
.\.venv\Scripts\python.exe -m pytest -v --basetemp "$env:TEMP\inventory-alert-pytest-$PID" -p no:cacheprovider
```

Expected: the full suite passes with no failures.

- [ ] **Step 5: Review the diff for secrets and scope**

Run:

```powershell
git diff --check
git diff -- .env.example README.md app tests
rg -n "app-secret|tenant-secret-token|FEISHU_NOTIFICATION_TEST_OPERATOR=董婧" app README.md .env.example
```

Expected:

- `git diff --check` has no output.
- Example secret strings appear only in tests.
- `FEISHU_NOTIFICATION_TEST_OPERATOR=董婧` appears only in documentation or tests, never as a production default.
- No unrelated files are changed.

- [ ] **Step 6: Commit documentation**

```powershell
git add .env.example README.md
git commit -m "docs: explain operator direct reminder rollout"
```

- [ ] **Step 7: Record final verification**

Run:

```powershell
git status --short
git log -5 --oneline
```

Expected: the worktree has no uncommitted implementation changes, and the recent history contains the configuration, counter, notifier, orchestration, and documentation commits from this plan.
