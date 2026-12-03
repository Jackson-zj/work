# Notification Modes Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Keep Base synchronization always active while routing private notifications through production, disabled, or test mode and always sending an execution-aware group summary.

**Architecture:** A validated `NotificationConfig` is loaded from YAML and passed explicitly into notification routing. Routing computes the production reminder population first, then selects production recipients, no recipients, or deduplicated test recipients; `NotificationStats` carries the active mode into the always-on group card.

**Tech Stack:** Python 3.13, dataclasses, PyYAML, pytest, lark-cli wrapper

## Global Constraints

- `mode` accepts only `production`, `disabled`, or `test`.
- Default mode is `disabled`.
- `test` requires at least one unique non-empty ID beginning with `ou_`.
- Base synchronization and handled-status reconciliation never depend on notification mode.
- Group Webhook always sends and reports mode, total reminders, operators due, attempted, succeeded, and failed.
- A private-message failure does not stop remaining private messages or the group summary.

---

### Task 1: Parse and Validate Notification Configuration

**Files:**
- Modify: `src/arrival_notification/config.py`
- Modify: `tests/test_config.py`
- Modify: `config.example.yaml`
- Modify: `config.yaml` (ignored local runtime configuration)

**Interfaces:**
- Produces: `NotificationConfig(mode: str, test_open_ids: tuple[str, ...])`.
- Produces: `AppConfig.notification: NotificationConfig`.

- [ ] **Step 1: Write failing configuration tests**

Add YAML fixtures and assertions for default `disabled`, explicit `production`, deduplicated `test` IDs, invalid mode rejection, and rejection of an empty or malformed test list:

```python
assert config.notification.mode == "test"
assert config.notification.test_open_ids == ("ou_test",)
with pytest.raises(ConfigError, match="notification.mode"):
    AppConfig.load(tmp_path)
```

- [ ] **Step 2: Run focused tests and verify RED**

Run: `.venv\Scripts\python.exe -m pytest tests/test_config.py -v`

Expected: failures because `AppConfig` has no `notification` field.

- [ ] **Step 3: Implement minimal parsing and validation**

Add the frozen dataclass, parse `raw.get("notification") or {}`, default mode to `disabled`, reject modes outside the three-value set, normalize and deduplicate `test_open_ids`, and require all test IDs to be non-empty strings beginning with `ou_` when mode is `test`.

- [ ] **Step 4: Update example and local YAML**

Set both files to:

```yaml
notification:
  mode: disabled
  test_open_ids:
    - REPLACE_ME
```

- [ ] **Step 5: Run focused tests and verify GREEN**

Run: `.venv\Scripts\python.exe -m pytest tests/test_config.py -v`

Expected: all configuration tests pass.

- [ ] **Step 6: Commit tracked files**

```powershell
git add src/arrival_notification/config.py tests/test_config.py config.example.yaml
git commit -m "feat: add notification mode configuration"
```

### Task 2: Route Private Messages and Summarize Actual Execution

**Files:**
- Modify: `src/arrival_notification/models.py`
- Modify: `src/arrival_notification/notifications.py`
- Modify: `src/arrival_notification/cli.py`
- Modify: `tests/test_feishu.py`

**Interfaces:**
- Consumes: `NotificationConfig` from Task 1.
- Changes: `notify_operators(records, mappings, base_url, sender, notification) -> NotificationStats`.
- Changes: `NotificationStats` gains `mode: str`.
- Keeps: `build_group_card(stats, base_url, status="success") -> dict`.

- [ ] **Step 1: Write failing notification tests**

Cover the following exact behavior:

```python
# production: existing per-operator counts and recipients
assert sender.calls == [("ou_a", 2), ("ou_b", 1)]

# disabled: no calls, but production population remains visible
assert sender.calls == []
assert stats.total_reminders == 3
assert stats.operators_due == 2

# test: every test recipient gets total pending count, not per-operator counts
assert sender.calls == [("ou_test_1", 3), ("ou_test_2", 3)]
assert stats.attempted == 2
```

Assert group-card text contains the mode label and all five numeric execution fields plus total reminders.

- [ ] **Step 2: Run focused tests and verify RED**

Run: `.venv\Scripts\python.exe -m pytest tests/test_feishu.py -v`

Expected: failures because routing has no notification config and stats have no mode.

- [ ] **Step 3: Implement mode-aware routing**

Compute grouped pending records once. For `production`, retain current per-operator delivery. For `disabled`, make no private calls. For `test`, send `build_operator_card(total_reminders, base_url)` once to each normalized test ID. Catch `LarkCliError` per recipient and continue. Return stats with the production population and actual delivery counters.

- [ ] **Step 4: Add mode to the group card and CLI wiring**

Render a Chinese label mapping (`production=正式通知`, `disabled=仅更新表格`, `test=测试通知`) and the six required summary rows. Pass `cfg.notification` from `cli.execute()` to `notify_operators`; keep `send_group_summary()` unconditional.

- [ ] **Step 5: Run focused and full tests**

Run: `.venv\Scripts\python.exe -m pytest tests/test_feishu.py -v`

Run: `.venv\Scripts\python.exe -m pytest -q`

Expected: all tests pass with no real network calls.

- [ ] **Step 6: Commit**

```powershell
git add src/arrival_notification/models.py src/arrival_notification/notifications.py src/arrival_notification/cli.py tests/test_feishu.py
git commit -m "feat: support disabled and test notifications"
```

### Task 3: Final Safety Verification

**Files:**
- Read only: `config.yaml`, `.env`, Git worktree

**Interfaces:**
- Consumes: Tasks 1-2.
- Produces: verification evidence only; no live Saihe or Feishu requests.

- [ ] **Step 1: Verify local safe default**

Parse `config.yaml` and assert mode is `disabled`, the configured test ID is present, and all 30 operator mappings remain unchanged.

- [ ] **Step 2: Verify full suite and diff hygiene**

Run `.venv\Scripts\python.exe -m pytest -q`, `git diff --check`, and `git status --short`.

Expected: all tests pass; no whitespace errors; ignored `.env` and `config.yaml` are not staged.

- [ ] **Step 3: Do not perform a live run**

Do not invoke `scripts/run.ps1`: even disabled mode still mutates the Base and sends the group Webhook. A live execution requires separate explicit authorization.
