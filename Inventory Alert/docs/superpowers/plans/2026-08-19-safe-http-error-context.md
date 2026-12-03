# Safe HTTP Error Context Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Preserve safe HTTP status, business code, trace ID, and sanitized message context across every external API client.

**Architecture:** Add platform-neutral response-context extraction to `app/http_retry.py`. Each client supplies its response field names and retains its existing public exception, authentication, parsing, retry, and non-idempotency behavior.

**Tech Stack:** Python 3.11+, httpx, logging, pytest

**Spec:** `docs/superpowers/specs/2026-08-19-safe-http-error-context-design.md`

## Global Constraints

- Never log response bodies, request bodies, URLs, headers, credentials, ASIN, SKU, or user IDs.
- Preserve existing public exception types and retry behavior.
- Follow test-first red-green cycles for every client group.

---

### Task 1: Common safe response context

**Files:** Modify `app/http_retry.py`; test `tests/test_http_retry.py`.

- [ ] Add failing tests for safe code, trace ID, Chinese message, malformed JSON, and secret/identifier redaction.
- [ ] Implement `safe_http_error_context` and run the common tests green.

### Task 2: Saihe, AIDA, and Jijia

**Files:** Modify the four sales/inventory clients and their tests.

- [ ] Add failing HTTP error tests for Listing, inventory, both Saihe token paths, AIDA sales, and Jijia token.
- [ ] Use the common formatter while preserving existing retry and Token refresh behavior.
- [ ] Run all external business-client tests green.

### Task 3: Feishu clients

**Files:** Modify directory, sheet, Base, and notifier clients and tests.

- [ ] Add failing tests for Token and business-request status/code/log_id retention.
- [ ] Preserve Base business retry policy and notifier non-idempotent behavior.
- [ ] Run all Feishu tests green.

### Task 4: Verification

- [ ] Run the complete pytest suite.
- [ ] Run `git diff --check` and inspect logs/errors for simulated secret values.
- [ ] Commit the verified feature branch and offer integration options.
