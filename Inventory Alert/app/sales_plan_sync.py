from __future__ import annotations

import os
import shutil
import uuid
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from app.kingsoft_reader import KingsoftWorkbookReader
from app.sales_plan_freshness import SyncReceipt, write_sync_receipt


class SalesPlanSyncError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class SyncResult:
    published_path: Path
    backup_path: Path | None
    receipt: SyncReceipt


def _source_id(source_url: str) -> str:
    return Path(urlparse(source_url).path).name or "kdocs"


def sync_sales_plan(
    downloader,
    destination: Path,
    receipt_path: Path,
    completed_at: datetime,
    source_url: str,
    reader=None,
    progress=None,
    validator=None,
) -> SyncResult:
    destination = destination.resolve()
    receipt_path = receipt_path.resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    receipt_path.unlink(missing_ok=True)
    temporary = destination.with_name(
        f"{destination.stem}.download-{uuid.uuid4().hex}{destination.suffix}"
    )
    backup = destination.with_name(
        f"{destination.stem}.previous{destination.suffix}"
    )
    published_backup: Path | None = None

    def stage(name: str):
        if progress is None:
            return nullcontext()
        return progress.stage(name)

    try:
        try:
            downloader.download(temporary)
        except Exception as exc:
            raise SalesPlanSyncError("sales plan download failed") from exc
        if not temporary.is_file() or temporary.stat().st_size == 0:
            raise SalesPlanSyncError("downloaded sales plan is empty")
        with stage("校验 Excel 内容"):
            try:
                validate = validator or (
                    reader or KingsoftWorkbookReader()
                ).load_sales_plan
                validate(temporary)
            except Exception as exc:
                raise SalesPlanSyncError(
                    "downloaded sales plan is invalid"
                ) from exc
        if destination.exists():
            with stage("备份现有销售计划"):
                shutil.copy2(destination, backup)
                published_backup = backup
        with stage("原子发布新文件"):
            os.replace(temporary, destination)
        with stage("计算摘要并写入同步回执"):
            try:
                receipt = write_sync_receipt(
                    receipt_path,
                    destination,
                    completed_at,
                    _source_id(source_url),
                )
            except Exception as exc:
                raise SalesPlanSyncError(
                    "sync receipt write failed"
                ) from exc
        return SyncResult(destination, published_backup, receipt)
    finally:
        temporary.unlink(missing_ok=True)
