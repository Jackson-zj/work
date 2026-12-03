from __future__ import annotations

import logging
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from zoneinfo import ZoneInfo

from app.config import Settings
from app.alert_engine import next_month
from app.kdocs_browser import KDocsBrowserDownloader
from app.kingsoft_reader import (
    DEPARTMENT1_SHEETS,
    KingsoftWorkbookReader,
    SalesPlanSource,
)
from app.sales_plan_freshness import FreshnessError, require_fresh_sales_plan
from app.sales_plan_sync import SalesPlanSyncError, sync_sales_plan
from app.sync_progress import SyncProgress
from app.sync_lock import SyncAlreadyRunning, exclusive_sync_lock


LOGGER = logging.getLogger("inventory_alert.sales_plan_sync")
LOG_FORMAT = "%(asctime)s %(levelname)s %(message)s"
LOG_MAX_BYTES = 5 * 1024 * 1024
LOG_BACKUP_COUNT = 5
DOWNLOAD_ATTEMPTS = 3
DOWNLOAD_RETRY_SECONDS = 5


@dataclass(frozen=True, slots=True)
class SalesPlanSyncTarget:
    name: str
    source_url: str
    destination: Path
    receipt_path: Path
    validator: Callable[[Path], object] | None = None


def validate_department1_sales_plan(
    path: Path,
    year: int,
    *,
    reader=None,
    required_months: tuple[str, ...] = (),
) -> None:
    reader = reader or KingsoftWorkbookReader()
    for dataset_id, country, sheet_name in (
        (dataset_id, country, sheet_name)
        for dataset_id, country, sheet_names in DEPARTMENT1_SHEETS
        for sheet_name in sheet_names
    ):
        reader.load_source(
            path,
            SalesPlanSource(
                dataset_id,
                country,
                sheet_name,
                "预估单量-终版",
                year,
                tuple(range(1, 13)),
                required_months,
            ),
        )


def build_sync_targets(
    settings: Settings,
    now: datetime,
) -> tuple[SalesPlanSyncTarget, ...]:
    local_now = now.astimezone(ZoneInfo(settings.timezone))
    current_month = f"{local_now.year:04d}-{local_now.month:02d}"
    following_month = next_month(current_month)
    required_months = (current_month, following_month, next_month(following_month))
    return (
        SalesPlanSyncTarget(
            "运营二部",
            settings.kdocs_share_url,
            settings.sales_plan_file_path,
            settings.sales_plan_sync_receipt_path,
            lambda path: KingsoftWorkbookReader().load_source(
                path,
                SalesPlanSource(
                    "department2_us", "US", "总表", "目标", settings.sales_plan_start_year,
                    required_months=required_months,
                ),
            ),
        ),
        SalesPlanSyncTarget(
            "运营一部",
            settings.department1_kdocs_share_url,
            settings.department1_sales_plan_file_path,
            settings.department1_sales_plan_sync_receipt_path,
            lambda path: validate_department1_sales_plan(
                path, settings.department1_sales_plan_start_year,
                required_months=required_months,
            ),
        ),
    )


def configure_sync_logging(
    log_path: Path,
    *,
    interactive: bool | None = None,
    stream=None,
) -> logging.Logger:
    log_path = log_path.resolve()
    log_path.parent.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("inventory_alert")
    logger.setLevel(logging.INFO)
    logger.propagate = False

    for handler in tuple(logger.handlers):
        if getattr(handler, "_sales_plan_sync_handler", False):
            handler.close()
            logger.removeHandler(handler)

    formatter = logging.Formatter(LOG_FORMAT)
    file_handler = RotatingFileHandler(
        log_path,
        maxBytes=LOG_MAX_BYTES,
        backupCount=LOG_BACKUP_COUNT,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)
    file_handler._sales_plan_sync_handler = True
    logger.addHandler(file_handler)

    console_handler = logging.StreamHandler(stream)
    console_handler.setLevel(
        logging.WARNING if interactive else logging.INFO
    )
    console_handler.setFormatter(formatter)
    console_handler._sales_plan_sync_handler = True
    logger.addHandler(console_handler)
    return logger


def run_sync(
    settings: Settings,
    now: datetime,
    downloader=None,
    sync_service=sync_sales_plan,
    progress=None,
    retry_sleep=time.sleep,
) -> bool:
    if settings.sales_plan_source != "kdocs_browser":
        LOGGER.error("SALES_PLAN_SOURCE must be kdocs_browser for automatic sync")
        return False
    try:
        for target in build_sync_targets(settings, now):
            try:
                require_fresh_sales_plan(
                    target.receipt_path,
                    target.destination,
                    now,
                    settings.timezone,
                )
            except FreshnessError:
                pass
            else:
                if target.validator is not None:
                    target.validator(target.destination)
                LOGGER.info(
                    "Skipping %s sales plan: today's verified sync exists",
                    target.name,
                )
                continue
            LOGGER.info("Syncing %s sales plan", target.name)
            for attempt in range(1, DOWNLOAD_ATTEMPTS + 1):
                target_downloader = downloader or KDocsBrowserDownloader(
                    target.source_url,
                    settings.kdocs_edge_path,
                    settings.kdocs_profile_dir,
                    settings.kdocs_download_timeout_seconds,
                    settings.kdocs_browser_headless,
                    progress=progress,
                    browser_engine=settings.kdocs_browser_engine,
                )
                try:
                    sync_service(
                        target_downloader,
                        target.destination,
                        target.receipt_path,
                        now,
                        target.source_url,
                        progress=progress,
                        validator=target.validator,
                    )
                    break
                except SalesPlanSyncError as exc:
                    retryable = str(exc) == "sales plan download failed"
                    if not retryable or attempt == DOWNLOAD_ATTEMPTS:
                        raise
                    LOGGER.warning(
                        "Retrying %s sales plan download: attempt=%d/%d",
                        target.name,
                        attempt + 1,
                        DOWNLOAD_ATTEMPTS,
                    )
                    retry_sleep(DOWNLOAD_RETRY_SECONDS)
    except Exception as exc:
        LOGGER.exception("Sales plan sync failed: %s", type(exc).__name__)
        return False
    LOGGER.info("Sales plan sync completed")
    return True


def cli() -> int:
    interactive = sys.stderr.isatty()
    try:
        configure_sync_logging(
            Path("logs/sales_plan_sync.log"),
            interactive=interactive,
        )
    except Exception as exc:
        sys.stderr.write(
            f"Log initialization failed: {type(exc).__name__}\n"
        )
        return 2

    progress = SyncProgress(LOGGER, interactive=interactive)
    try:
        with progress.stage("初始化同步环境"):
            settings = Settings.from_env()
    except Exception as exc:
        LOGGER.exception("Configuration failed: %s", type(exc).__name__)
        return 2

    now = datetime.now(tz=ZoneInfo(settings.timezone))
    try:
        with exclusive_sync_lock(Path("data/sales_plan_sync.lock")):
            succeeded = run_sync(settings, now, progress=progress)
    except SyncAlreadyRunning:
        LOGGER.error("Another sales plan sync is already running")
        return 1
    if succeeded:
        progress.finish()
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(cli())
