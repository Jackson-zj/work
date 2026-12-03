# Saihe Auth and Operator Sync Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the static Saihe API key with client-credential token authentication and populate `config.yaml` with active members of 运营部 and 数据中心, including descendants.

**Architecture:** `AppConfig` owns the two Saihe credentials, while `SaiheClient` obtains one in-memory token per process and refreshes once on an unauthorized business response. Feishu membership discovery is a read-only, user-identity CLI workflow; only after the complete result is validated is the local YAML mapping replaced.

**Tech Stack:** Python 3.13, requests, pytest, PyYAML, PowerShell, lark-cli, Feishu Contact v3 OpenAPI

## Global Constraints

- Keep `customerId=1536`, `warehouseID="275"`, and `stockOrderType=1` fixed.
- Never print or persist the Saihe client secret or issued token.
- Initialization requires only `FEISHU_OWNER_OPEN_ID`; normal runs require all runtime credentials.
- Include all active members of 运营部 and 数据中心 and every descendant department.
- Abort without changing `config.yaml` if department resolution is ambiguous or any page fails.
- Preserve every non-`operators` key in `config.yaml`.

---

### Task 1: Migrate Saihe Configuration

**Files:**
- Modify: `.env.example`
- Modify: `config.example.yaml`
- Modify: `src/arrival_notification/config.py`
- Modify: `tests/test_config.py`

**Interfaces:**
- Produces: `SaiheConfig.client_id: str` and `SaiheConfig.client_secret: str`.
- Removes: `SaiheConfig.api_key`, `SaiheConfig.api_key_header`, `SAIHE_API_KEY`, and YAML `api_key_header`.

- [ ] **Step 1: Write failing configuration tests**

Update the test environment to set `SAIHE_CLIENT_ID=client-id` and `SAIHE_CLIENT_SECRET=client-secret`. Assert both fields load, assert a normal run reports `SAIHE_CLIENT_SECRET is required` when missing, and assert initialization loads empty client credentials without failing.

- [ ] **Step 2: Run the focused tests and verify RED**

Run: `.venv\Scripts\python.exe -m pytest tests/test_config.py -v`

Expected: failures because `SaiheConfig` has no client credential fields and still requires `SAIHE_API_KEY`.

- [ ] **Step 3: Implement the minimal configuration migration**

Change the dataclass and `AppConfig.load()` variable list to use:

```python
"SAIHE_CLIENT_ID", "SAIHE_CLIENT_SECRET"
```

Construct `SaiheConfig` with `client_id=values["SAIHE_CLIENT_ID"]` and `client_secret=values["SAIHE_CLIENT_SECRET"]`. Replace the API key line in `.env.example` with the two credential lines and remove `api_key_header` from `config.example.yaml`.

- [ ] **Step 4: Run configuration tests and verify GREEN**

Run: `.venv\Scripts\python.exe -m pytest tests/test_config.py -v`

Expected: all configuration tests pass.

- [ ] **Step 5: Commit**

```powershell
git add .env.example config.example.yaml src/arrival_notification/config.py tests/test_config.py
git commit -m "refactor: use saihe client credentials"
```

### Task 2: Add Token Authentication and One-Time Refresh

**Files:**
- Modify: `src/arrival_notification/saihe.py`
- Modify: `tests/test_saihe.py`

**Interfaces:**
- Consumes: `SaiheConfig.client_id` and `SaiheConfig.client_secret` from Task 1.
- Produces: `SaiheClient._authenticate() -> str`; `_post(path, payload) -> dict` obtains/caches a token and refreshes once after `status == "unauthorized"`.

- [ ] **Step 1: Write failing authentication tests**

Extend the fake session to record URL, JSON, and headers. Add tests asserting:

```python
assert calls[0].url.endswith("/api/Authorize/Auth/GetToken")
assert calls[0].json == {
    "customerId": 1536,
    "clientId": "client-id",
    "clientSecret": "REPLACE_ME",
}
assert calls[1].headers["Authorization"] == "Bearer token-1"
```

Add a sequence `token-1 -> unauthorized -> token-2 -> success` and assert exactly two authentication requests and one replay. Add a second unauthorized response and assert `SaiheApiError` without a third authentication request. Add an authentication error whose server message contains the secret and assert the exception string does not contain it.

- [ ] **Step 2: Run focused tests and verify RED**

Run: `.venv\Scripts\python.exe -m pytest tests/test_saihe.py -v`

Expected: failures because requests still use the static API-key header and never call GetToken.

- [ ] **Step 3: Implement minimal token handling**

Add an in-memory `_token: str | None`. `_authenticate()` posts the credential body with the existing timeout, requires `status == "success"` and a non-empty top-level `token`, stores it, and raises the fixed message `Saihe authentication failed` otherwise. `_post()` sends `Authorization: Bearer <token>` and, only on the first `unauthorized` result, clears the token, authenticates again, and replays once. Preserve the existing connection/timeout retry behavior and successful `data` validation.

- [ ] **Step 4: Run Saihe tests and verify GREEN**

Run: `.venv\Scripts\python.exe -m pytest tests/test_saihe.py -v`

Expected: all Saihe tests pass.

- [ ] **Step 5: Run the complete suite**

Run: `.venv\Scripts\python.exe -m pytest -q`

Expected: all tests pass with no warnings or errors.

- [ ] **Step 6: Commit**

```powershell
git add src/arrival_notification/saihe.py tests/test_saihe.py
git commit -m "feat: authenticate saihe with client credentials"
```

### Task 3: Discover Feishu Departments and Replace Operator Mapping

**Files:**
- Modify: `.env` (local, ignored)
- Modify: `config.yaml` (local, ignored)

**Interfaces:**
- Consumes: Feishu user login and Contact v3 read permissions.
- Produces: `config.yaml` mapping `operators: {display_name: open_id}`.

- [ ] **Step 1: Migrate local environment names without exposing values**

Replace the local `SAIHE_API_KEY` key with empty `SAIHE_CLIENT_ID=` and `SAIHE_CLIENT_SECRET=` entries. Do not print values. Verify only key presence and non-empty status.

- [ ] **Step 2: Verify user authentication**

Run: `lark-cli auth status --json --verify`

Expected: `identity=user`, `verified=true`, and a valid user token. If a Contact scope is missing, start the documented user authorization flow for the exact missing scope; do not authenticate the bot as a user.

- [ ] **Step 3: Resolve both target departments exactly**

For each target name, run with user identity:

```powershell
lark-cli api POST /open-apis/contact/v3/departments/search --params '{"user_id_type":"open_id","department_id_type":"open_department_id","page_size":50}' --data '{"query":"运营部"}' --as user --format json
```

Repeat for `数据中心`, follow `page_token` until complete, filter to exact `name` matches, and require exactly one active department per target.

- [ ] **Step 4: Recursively enumerate departments and active users**

For each resolved open department ID, page through:

```text
GET /open-apis/contact/v3/departments/:department_id/children
GET /open-apis/contact/v3/users/find_by_department
```

Use `department_id_type=open_department_id`, `user_id_type=open_id`, and maximum supported page sizes. Traverse every child department, retain users whose status is active and whose `open_id` is non-empty, and deduplicate by open_id.

- [ ] **Step 5: Validate and write `operators` atomically**

Report the two root departments, discovered department count, and deduplicated user count without changing the file. Generate keys as the person's name; for duplicate names use `姓名（部门路径）`. Load `config.yaml` as UTF-8 YAML, replace only `operators`, write a temporary sibling file, parse it again, then atomically replace `config.yaml`.

- [ ] **Step 6: Verify local configuration and full tests**

Check that every operator value matches `^ou_`, values are unique, both target roots contributed at least one active member, and all non-operator config fields retain their previous values. Run: `.venv\Scripts\python.exe -m pytest -q`.

Expected: complete test suite passes; `.env` and `config.yaml` remain ignored and absent from `git status --short`.

### Task 4: Final Runtime Readiness Check

**Files:**
- Read only: `.env`, `config.yaml`, `runtime/arrival_notification.sqlite3`

**Interfaces:**
- Consumes: completed Tasks 1-3.
- Produces: a readiness report; it does not run the business workflow or send notifications.

- [ ] **Step 1: Check required settings without printing secrets**

Verify non-empty status for `SAIHE_BASE_URL`, `SAIHE_CLIENT_ID`, `SAIHE_CLIENT_SECRET`, `FEISHU_APP_ID`, `FEISHU_APP_SECRET`, `FEISHU_WEBHOOK_URL`, and `FEISHU_OWNER_OPEN_ID`.

- [ ] **Step 2: Verify persisted Base identity**

Read `Repository(Path("runtime/arrival_notification.sqlite3")).get_feishu_resource()` and assert it still references `Oz0qbWB6UaUM1asTPoxcNUjOnah` and table `tblWPKmgr7l0ekN9`.

- [ ] **Step 3: Verify repository state**

Run `git status --short` and confirm only intentional tracked changes/commits exist and no local secret file is staged.

- [ ] **Step 4: Report remaining external prerequisites**

If any credential or permission is missing, name only the missing setting/scope. Do not run `scripts/run.ps1`, because it would query production systems, mutate the Base, and send real notifications; wait for explicit authorization for that live run.
