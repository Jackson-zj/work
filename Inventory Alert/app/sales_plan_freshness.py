from __future__ import annotations

import hashlib
import json
import os
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo


class FreshnessError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class SyncReceipt:
    completed_at: str
    file_path: str
    file_size: int
    sha256: str
    source_id: str


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_sync_receipt(
    receipt_path: Path,
    file_path: Path,
    completed_at: datetime,
    source_id: str,
) -> SyncReceipt:
    if completed_at.tzinfo is None or completed_at.utcoffset() is None:
        raise ValueError("completed_at must include a timezone")
    resolved_file = file_path.resolve()
    receipt = SyncReceipt(
        completed_at=completed_at.isoformat(),
        file_path=str(resolved_file),
        file_size=resolved_file.stat().st_size,
        sha256=file_sha256(resolved_file),
        source_id=source_id,
    )
    receipt_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = receipt_path.with_suffix(receipt_path.suffix + ".sync-tmp")
    temporary.write_text(
        json.dumps(asdict(receipt), ensure_ascii=False, sort_keys=True),
        encoding="utf-8",
    )
    os.replace(temporary, receipt_path)
    return receipt


def _read_receipt(receipt_path: Path) -> SyncReceipt:
    if not receipt_path.is_file():
        raise FreshnessError("sync receipt is missing")
    try:
        raw = json.loads(receipt_path.read_text(encoding="utf-8"))
        return SyncReceipt(
            completed_at=str(raw["completed_at"]),
            file_path=str(raw["file_path"]),
            file_size=int(raw["file_size"]),
            sha256=str(raw["sha256"]),
            source_id=str(raw["source_id"]),
        )
    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise FreshnessError("sync receipt is invalid") from exc


def require_fresh_sales_plan(
    receipt_path: Path,
    file_path: Path,
    now: datetime,
    timezone: str,
) -> SyncReceipt:
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must include a timezone")
    receipt = _read_receipt(receipt_path)
    try:
        completed_at = datetime.fromisoformat(receipt.completed_at)
    except ValueError as exc:
        raise FreshnessError("sync receipt is invalid") from exc
    if completed_at.tzinfo is None or completed_at.utcoffset() is None:
        raise FreshnessError("sync receipt is invalid")
    zone = ZoneInfo(timezone)
    if completed_at.astimezone(zone).date() != now.astimezone(zone).date():
        raise FreshnessError("sales plan sync is not from today")
    resolved = file_path.resolve()
    if Path(receipt.file_path) != resolved:
        raise FreshnessError("sales plan path does not match sync receipt")
    if not resolved.is_file():
        raise FreshnessError("sales plan file is missing")
    if resolved.stat().st_size != receipt.file_size:
        raise FreshnessError("sales plan size does not match sync receipt")
    if file_sha256(resolved) != receipt.sha256:
        raise FreshnessError("sales plan checksum does not match sync receipt")
    return receipt
