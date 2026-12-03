# README Operator Initialization Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Document how to install and run the one-time `init-operators` command.

**Architecture:** Update only `README.md`; keep the installed command as the primary path and the `PYTHONPATH` module invocation as the fallback.

**Tech Stack:** Markdown, PowerShell, Python CLI

## Global Constraints

- Explain that initialization backfills `operator` and removes unconfigured pending orders.
- State that later incremental runs maintain the field automatically.
- Do not change application code.

---

### Task 1: Update and verify README usage

**Files:**
- Modify: `README.md`

**Interfaces:**
- Consumes: CLI command `init-operators --project-dir <path>`.
- Produces: Copy-pasteable installed and no-install PowerShell examples.

- [ ] Add `python -m pip install -e .` to project initialization.
- [ ] Add an operator initialization section containing:

```powershell
arrival-notification init-operators --project-dir D:\workspace\Arrival_Notification
```

- [ ] Add the no-install fallback:

```powershell
$env:PYTHONPATH = "$PWD\src"
python -m arrival_notification.cli init-operators --project-dir "$PWD"
```

- [ ] Explain the command's backfill, deletion, one-time execution, retry, and later incremental maintenance behavior.
- [ ] Run `$env:PYTHONPATH="$PWD\src"; python -m arrival_notification.cli --help` and confirm `init-operators` appears.
- [ ] Run `git diff --check`, review the README diff, and commit with `docs: document operator initialization command`.
