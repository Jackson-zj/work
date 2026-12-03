# Lark Private Card Delivery Fix Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make interactive private cards send reliably on Windows, expose delivery failures safely, and remove broken card icons.

**Architecture:** Resolve an npm `lark-cli.cmd` launcher to its Node executable and JavaScript entry before invoking subprocess, so JSON never passes through `cmd.exe`. Keep notification delivery isolated per recipient, add redacted warning logs, and render both cards without a header icon.

**Tech Stack:** Python 3.13, subprocess, pathlib, logging, pytest, lark-cli.

## Global Constraints

- Do not resend the 14 notifications that failed on 2026-08-07.
- Do not change recipients, notification modes, card body copy, buttons, or theme colors.
- Never log full open IDs, card payloads, order numbers, or secrets.
- Preserve direct execution for non-`.cmd` CLI paths.

---

### Task 1: Safe Windows lark-cli invocation

**Files:**
- Modify: `src/arrival_notification/lark_cli.py`
- Test: `tests/test_feishu.py`

**Interfaces:**
- Consumes: `LarkCli(executable: str, runner=subprocess.run)` and `LarkCli.run(args, identity="bot")`.
- Produces: `LarkCli.command_prefix() -> list[str]`, returning either `[node_path, run_js_path]` for `lark-cli.cmd` or `[executable]` otherwise.

- [ ] **Step 1: Write failing tests for command resolution and argument preservation**

Add tests that create a temporary npm-style `lark-cli.cmd` beside `node_modules/@larksuite/cli/scripts/run.js`, inject a known Node path, call `send_private_card()`, and assert the runner receives `node`, `run.js`, and the unchanged JSON containing `<font>`. Add a second test asserting a non-`.cmd` executable stays first in the command.

- [ ] **Step 2: Run the focused tests and verify RED**

Run: `.\.venv\Scripts\python.exe -m pytest tests/test_feishu.py -k "cmd_launcher or non_cmd_executable" -v`

Expected: FAIL because `command_prefix()` does not exist and the runner still receives `lark-cli.cmd`.

- [ ] **Step 3: Implement minimal launcher resolution**

In `LarkCli`, accept an injectable `node_finder=shutil.which`. For a `.cmd` executable, require both a resolved `node` and `<cmd-parent>/node_modules/@larksuite/cli/scripts/run.js`; return those two paths as the subprocess prefix. Raise `LarkCliError("lark-cli Node entry unavailable")` when either is missing. Build subprocess arguments as `[*self.command_prefix(), *args, "--as", identity, "--format", "json"]`.

- [ ] **Step 4: Add and pass the missing-entry error test**

Add a test with a `.cmd` path whose sibling `run.js` is absent and assert `LarkCliError("lark-cli Node entry unavailable")`. Run all Task 1 tests and expect PASS.

- [ ] **Step 5: Commit Task 1**

```powershell
git add src/arrival_notification/lark_cli.py tests/test_feishu.py
git commit -m "fix: invoke lark cli without cmd parsing"
```

### Task 2: Redacted per-recipient failure logging

**Files:**
- Modify: `src/arrival_notification/notifications.py`
- Test: `tests/test_feishu.py`

**Interfaces:**
- Consumes: failures raised as `LarkCliError` from `sender.send_private_card(open_id, card)`.
- Produces: warning `运营私聊发送失败 recipient=***<last4> error=<message>` while preserving `NotificationStats` behavior.

- [ ] **Step 1: Write a failing logging test**

Use `caplog` with one failing and one succeeding recipient. Assert delivery continues, counts remain attempted=2/succeeded=1/failed=1, the warning contains only the failing ID's last four characters and error message, and does not contain the full open ID.

- [ ] **Step 2: Run the test and verify RED**

Run: `.\.venv\Scripts\python.exe -m pytest tests/test_feishu.py -k "logs_redacted_private_delivery_failure" -v`

Expected: FAIL because no warning is currently emitted.

- [ ] **Step 3: Implement minimal redacted logging**

Create a module logger with `logging.getLogger(__name__)`. In the existing `except LarkCliError as exc` block, increment `failed` and call `logger.warning(...)` with `"***" + open_id[-4:]` and `str(exc)`; do not log the card or mapping.

- [ ] **Step 4: Run notification tests and verify GREEN**

Run: `.\.venv\Scripts\python.exe -m pytest tests/test_feishu.py -k "notification or delivery_failure" -v`

Expected: PASS.

- [ ] **Step 5: Commit Task 2**

```powershell
git add src/arrival_notification/notifications.py tests/test_feishu.py
git commit -m "fix: log private delivery failures safely"
```

### Task 3: Remove broken card icons and verify end to end

**Files:**
- Modify: `src/arrival_notification/notifications.py`
- Test: `tests/test_feishu.py`

**Interfaces:**
- Consumes: `build_operator_card()` and `build_group_card()`.
- Produces: card headers without an `icon` field; all other card content remains unchanged.

- [ ] **Step 1: Write failing icon regression assertions**

Extend both card-style tests with `assert "icon" not in header`.

- [ ] **Step 2: Run the focused tests and verify RED**

Run: `.\.venv\Scripts\python.exe -m pytest tests/test_feishu.py -k "operator_card_uses_yellow_alert_style or group_card_uses_inventory_warning_grid_style" -v`

Expected: FAIL because both headers contain `notice_colorful`.

- [ ] **Step 3: Remove the two icon fields**

Delete only `"icon":{"tag":"standard_icon","token":"notice_colorful"}` from both header dictionaries.

- [ ] **Step 4: Run full automated verification**

Run: `.\.venv\Scripts\python.exe -m pytest -v`

Expected: all tests PASS.

- [ ] **Step 5: Run a no-send real CLI verification**

Use the production launcher resolution and call `im +messages-send` with the generated operator card plus `--dry-run`. Assert exit code 0 and JSON response `ok: true`; do not make an actual API send.

- [ ] **Step 6: Review the diff and commit Task 3**

Run `git diff --check` and confirm unrelated pre-existing worktree changes remain untouched.

```powershell
git add src/arrival_notification/notifications.py tests/test_feishu.py
git commit -m "fix: remove broken notification icons"
```
