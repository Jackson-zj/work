# Saihe Listing Request Compatibility Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the Saihe Listing request satisfy the documented and server-enforced request model.

**Architecture:** Preserve the existing `SaiheClient` flow and add only the missing documented filter fields to its Listing request body. Lock the wire format with a request-capture regression test before changing production code.

**Tech Stack:** Python 3.11+, httpx, pytest

## Global Constraints

- Never print or persist ClientID, ClientSecret, access tokens, the Feishu webhook, product details, or complete upstream responses.
- Preserve the current ASIN batching, pagination, authentication retry, and inventory parsing behavior.
- Empty time strings mean no time-range filtering.

---

### Task 1: Align the Listing request model

**Files:**
- Modify: `tests/test_saihe_client.py`
- Modify: `app/saihe_client.py`

**Interfaces:**
- Consumes: `SaiheClient.get_listing_stock(asins: Collection[str]) -> list[ListingStock]`
- Produces: A Listing request whose `input` includes `status`, `onSelfStartTime`, `onSelfEndTime`, `updateStartTime`, and `updateEndTime`.

- [ ] **Step 1: Write the failing request-body assertions**

Add these assertions to `test_auth_and_listing_request` after decoding the captured Listing request:

```python
assert body["input"]["status"] == 0
assert body["input"]["onSelfStartTime"] == ""
assert body["input"]["onSelfEndTime"] == ""
assert body["input"]["updateStartTime"] == ""
assert body["input"]["updateEndTime"] == ""
```

- [ ] **Step 2: Verify the regression test fails**

Run: `.\.venv\Scripts\python.exe -m pytest tests/test_saihe_client.py::test_auth_and_listing_request -v`

Expected: FAIL with `KeyError: 'status'`.

- [ ] **Step 3: Add the documented fields to the request**

Extend the `input` mapping in `SaiheClient._listing_page` with:

```python
"status": 0,
"onSelfStartTime": "",
"onSelfEndTime": "",
"updateStartTime": "",
"updateEndTime": "",
```

- [ ] **Step 4: Verify automated tests**

Run: `.\.venv\Scripts\python.exe -m pytest -v`

Expected: all tests PASS.

- [ ] **Step 5: Verify against Saihe without sending Feishu messages**

Load the configured workbook, call `SaiheClient.get_listing_stock` directly, and print only whether the call succeeded plus the returned row count.

Expected: no HTTP 400 or `SaiheApiError`; output contains no credentials, tokens, webhook URL, product identifiers, or response body.

