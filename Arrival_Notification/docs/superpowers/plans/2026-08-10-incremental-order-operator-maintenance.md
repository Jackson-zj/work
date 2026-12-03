# Incremental Order Operator Maintenance Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Store `ServiceAdminName` on pending orders, filter incremental synchronization by configured operators, and provide a retryable one-time backfill command.

**Architecture:** SQLite owns the operator value and performs guarded pending-only updates/deletes transactionally. Incremental synchronization classifies normalized Saihe rows before committing them; a separate CLI command fetches all pending details first and then applies one atomic backfill.

**Tech Stack:** Python 3.11, SQLite, argparse, pytest

## Global Constraints

- Only `pending` orders may be deleted because their operator is not configured.
- Daily runs do not perform an operator backfill scan.
- `completed` and `voided` history remains unchanged.
- Existing inventory evaluation filtering remains as a non-mutating safeguard.

---

### Task 1: Persist and safely mutate order operators

**Files:**
- Modify: `src/arrival_notification/db.py`
- Test: `tests/test_db.py`

**Interfaces:**
- Produces: `Repository.initialize_pending_operators(operators: dict[str, str], excluded_codes: list[str]) -> tuple[int, int]`
- Produces: extended `Repository.commit_discovered_range(normal_orders, excluded_codes, voided_codes, next_date, discovered_at) -> int`

- [ ] Add failing migration tests proving both current and legacy databases gain nullable `operator` without losing rows.
- [ ] Add failing repository tests proving configured pending rows are updated, excluded pending rows are deleted, and completed/voided rows are untouched.
- [ ] Run `pytest tests/test_db.py -v` and confirm the new tests fail for the missing column and methods.
- [ ] Add `operator TEXT` to both schema definitions. For databases already supporting `voided`, use `ALTER TABLE orders ADD COLUMN operator TEXT`; for older status schemas, rebuild using explicit column names and select `NULL` for `operator`.
- [ ] Implement initialization and incremental commit writes as parameterized statements inside existing SQLite transactions. Incremental upsert updates `source_add_time`, `source_update_time`, and `operator` only for existing `pending` rows; excluded deletion includes `AND status='pending'`.
- [ ] Run `pytest tests/test_db.py -v` and commit with `feat: persist order operators`.

### Task 2: Filter incremental synchronization

**Files:**
- Modify: `src/arrival_notification/sync.py`
- Modify: `src/arrival_notification/cli.py`
- Test: `tests/test_core.py`
- Test: `tests/test_cli.py`

**Interfaces:**
- Changes: `sync_complete_days(repo, source, today, timezone, initial_date, allowed_operators) -> int`
- Consumes normalized list fields `orderCode`, `orderStatus`, and `serviceAdminName`.

- [ ] Add failing sync tests with configured, unconfigured, and missing `serviceAdminName` rows. Assert configured rows persist their operator, excluded new rows are absent, excluded existing pending rows are deleted, historical rows survive, and the cursor advances only on transaction success.
- [ ] Run the focused sync tests and confirm signature/filtering failures.
- [ ] Classify status-0 rows by membership in `allowed_operators`; send configured rows and excluded order codes to the repository in one commit. Treat missing/unrecognized names as excluded.
- [ ] Pass `set(cfg.operator_open_ids)` from the normal CLI run. Keep `evaluate_pending_orders` unchanged and non-mutating.
- [ ] Update CLI fakes/assertions for the new sync argument, run `pytest tests/test_core.py tests/test_cli.py -v`, and commit with `feat: filter incremental orders by operator`.

### Task 3: Add the one-time initialization command

**Files:**
- Modify: `src/arrival_notification/cli.py`
- Test: `tests/test_cli.py`

**Interfaces:**
- Produces: `initialize_operators(project_dir: Path, logger: logging.Logger | None = None) -> int`
- CLI command: `arrival-notification init-operators --project-dir <path>`

- [ ] Add failing CLI tests proving the command reads every pending code, fetches each order detail, atomically supplies configured mappings and excluded codes to the repository, and does not initialize/read/write the Feishu Base.
- [ ] Add a failure test proving a detail request exception prevents the repository initialization method from being called and returns CLI exit code 1.
- [ ] Run the focused CLI tests and confirm the command is not recognized.
- [ ] Implement `initialize_operators`: load normal configuration, initialize the repository and Saihe client, fetch all pending details into memory, partition by `OrderDetail.operator`, then call `Repository.initialize_pending_operators` once and log updated/deleted counts.
- [ ] Extend argparse choices to `init`, `run`, and `init-operators`; route the new command separately so it skips Excel import and all Feishu operations.
- [ ] Run `pytest tests/test_cli.py -v` and commit with `feat: add operator initialization command`.

### Task 4: Regression verification

**Files:**
- Verify only; update documentation only if command usage is already documented in an existing operator-sync guide.

**Interfaces:**
- Verifies all interfaces introduced by Tasks 1-3.

- [ ] Run `pytest -q` and require the full suite to pass.
- [ ] Run `python -m arrival_notification.cli --help` and verify `init-operators` is listed.
- [ ] Run `git diff --check` and inspect `git status --short` for unintended files.
- [ ] Commit any necessary command-usage documentation as `docs: document operator initialization`; otherwise leave no verification-only commit.
