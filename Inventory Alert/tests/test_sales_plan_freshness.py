from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest


NOW = datetime(2026, 7, 24, 1, 0, tzinfo=UTC)


def publish_receipt(tmp_path, completed_at=NOW):
    from app.sales_plan_freshness import write_sync_receipt

    plan = tmp_path / "plan.xlsx"
    plan.write_bytes(b"current-plan")
    receipt = tmp_path / "sync.json"
    write_sync_receipt(receipt, plan, completed_at, "cvf2ATpWxKTx")
    return plan, receipt


def test_valid_receipt_matches_current_plan(tmp_path):
    from app.sales_plan_freshness import require_fresh_sales_plan

    plan, receipt = publish_receipt(tmp_path)

    value = require_fresh_sales_plan(
        receipt, plan, NOW + timedelta(hours=1), "Asia/Shanghai"
    )

    assert value.file_size == len(b"current-plan")
    assert value.source_id == "cvf2ATpWxKTx"


@pytest.mark.parametrize(
    ("mutation", "message"),
    [
        ("missing", "missing"),
        ("old", "not from today"),
        ("path", "path"),
        ("size", "size"),
        ("digest", "checksum"),
        ("json", "invalid"),
    ],
)
def test_invalid_receipt_is_rejected(tmp_path, mutation, message):
    from app.sales_plan_freshness import FreshnessError, write_sync_receipt
    from app.sales_plan_freshness import require_fresh_sales_plan

    plan = tmp_path / "plan.xlsx"
    plan.write_bytes(b"current-plan")
    receipt = tmp_path / "sync.json"
    completed_at = NOW - timedelta(days=1) if mutation == "old" else NOW
    write_sync_receipt(receipt, plan, completed_at, "source")

    if mutation == "missing":
        receipt.unlink()
    elif mutation == "path":
        data = json.loads(receipt.read_text(encoding="utf-8"))
        data["file_path"] = str(tmp_path / "other.xlsx")
        receipt.write_text(json.dumps(data), encoding="utf-8")
    elif mutation == "size":
        plan.write_bytes(b"different-size")
    elif mutation == "digest":
        plan.write_bytes(b"changed-plan")
    elif mutation == "json":
        receipt.write_text("{", encoding="utf-8")

    with pytest.raises(FreshnessError, match=message):
        require_fresh_sales_plan(receipt, plan, NOW, "Asia/Shanghai")
