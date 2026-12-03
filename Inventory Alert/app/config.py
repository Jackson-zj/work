from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv


class ConfigurationError(ValueError):
    """Raised when required job configuration is missing or invalid."""


def _env_bool(name: str, default: str) -> bool:
    value = os.getenv(name, default).strip().lower()
    if value in {"1", "true", "yes", "on"}:
        return True
    if value in {"0", "false", "no", "off"}:
        return False
    raise ConfigurationError(f"{name} must be a boolean")


@dataclass(frozen=True, slots=True)
class Settings:
    saihe_base_url: str
    saihe_customer_id: int
    saihe_client_id: str = field(repr=False)
    saihe_client_secret: str = field(repr=False)
    feishu_webhook_url: str = field(repr=False)
    feishu_app_id: str = ""
    feishu_app_secret: str = field(default="", repr=False)
    feishu_folder_token: str = field(default="", repr=False)
    sales_plan_source: str = "xlsx"
    sales_plan_file_path: Path = Path("plan.xlsx")
    state_db_path: Path = Path("data/inventory_alert.db")
    timezone: str = "Asia/Shanghai"
    feishu_notification_test_operator: str = ""
    kdocs_share_url: str = ""
    kdocs_edge_path: Path = Path(
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
    )
    kdocs_profile_dir: Path = Path("")
    sales_plan_sync_receipt_path: Path = Path("data/sales_plan_sync.json")
    kdocs_download_timeout_seconds: int = 900
    kdocs_browser_headless: bool = True
    kdocs_browser_engine: str = "playwright_chromium"
    aida_sales_base_url: str = "https://aida-new.irobotbox.com"
    aida_sales_token: str = field(default="", repr=False)
    aida_sales_user_id: int = 0
    aida_sales_batch_size: int = 200
    department1_sales_plan_file_path: Path = Path(
        "data/欧洲目标new.xlsx"
    )
    department1_kdocs_share_url: str = ""
    department1_sales_plan_sync_receipt_path: Path = Path(
        "data/department1_sales_plan_sync.json"
    )
    tail_takeover_file_path: Path = Path("data/尾部接管产品.csv")
    sku_mapping_file_path: Path = Path("data/SKU映射.xlsx")
    jijia_base_url: str = "https://open.gerpgo.com"
    jijia_app_id: str = ""
    jijia_app_key: str = field(default="", repr=False)
    jijia_asin_batch_size: int = 20
    jijia_page_size: int = 100
    jijia_min_request_interval_seconds: float = 5.0
    sales_plan_start_year: int = 2026
    department1_sales_plan_start_year: int = 2026

    @classmethod
    def from_env(cls) -> "Settings":
        load_dotenv()
        required = (
            "SAIHE_BASE_URL",
            "SAIHE_CUSTOMER_ID",
            "SAIHE_CLIENT_ID",
            "SAIHE_CLIENT_SECRET",
            "AIDA_SALES_TOKEN",
            "AIDA_SALES_USER_ID",
            "FEISHU_WEBHOOK_URL",
            "FEISHU_APP_ID",
            "FEISHU_APP_SECRET",
            "FEISHU_FOLDER_TOKEN",
            "SALES_PLAN_SOURCE",
            "SALES_PLAN_FILE_PATH",
            "DEPARTMENT1_SALES_PLAN_FILE_PATH",
            "JIJIA_APP_ID",
            "JIJIA_APP_KEY",
        )
        missing = [name for name in required if not os.getenv(name, "").strip()]
        if os.getenv("SALES_PLAN_SOURCE", "").strip().lower() == "kdocs_browser":
            missing.extend(
                name
                for name in (
                    "KDOCS_SHARE_URL",
                    "DEPARTMENT1_KDOCS_SHARE_URL",
                )
                if not os.getenv(name, "").strip()
            )
        if missing:
            raise ConfigurationError(f"Missing required configuration: {', '.join(missing)}")
        try:
            customer_id = int(os.environ["SAIHE_CUSTOMER_ID"])
        except ValueError as exc:
            raise ConfigurationError("SAIHE_CUSTOMER_ID must be an integer") from exc
        try:
            aida_sales_user_id = int(os.environ["AIDA_SALES_USER_ID"])
        except ValueError as exc:
            raise ConfigurationError(
                "AIDA_SALES_USER_ID must be an integer"
            ) from exc
        try:
            aida_sales_batch_size = int(
                os.getenv("AIDA_SALES_BATCH_SIZE", "200")
            )
        except ValueError as exc:
            raise ConfigurationError(
                "AIDA_SALES_BATCH_SIZE must be an integer"
            ) from exc
        if aida_sales_batch_size <= 0:
            raise ConfigurationError(
                "AIDA_SALES_BATCH_SIZE must be positive"
            )
        try:
            jijia_asin_batch_size = int(
                os.getenv("JIJIA_ASIN_BATCH_SIZE", "20")
            )
            jijia_page_size = int(
                os.getenv("JIJIA_PAGE_SIZE", "100")
            )
            jijia_interval = float(
                os.getenv(
                    "JIJIA_MIN_REQUEST_INTERVAL_SECONDS", "5"
                )
            )
        except ValueError as exc:
            raise ConfigurationError(
                "Jijia batch, page and interval settings "
                "must be numeric"
            ) from exc
        if (
            not 1 <= jijia_asin_batch_size <= 20
            or not 1 <= jijia_page_size <= 100
            or jijia_interval < 5
        ):
            raise ConfigurationError(
                "Jijia limits require ASIN batch <= 20, "
                "page size <= 100 and interval >= 5"
            )
        try:
            download_timeout = int(
                os.getenv("KDOCS_DOWNLOAD_TIMEOUT_SECONDS", "900")
            )
        except ValueError as exc:
            raise ConfigurationError(
                "KDOCS_DOWNLOAD_TIMEOUT_SECONDS must be an integer"
            ) from exc
        if download_timeout <= 0:
            raise ConfigurationError(
                "KDOCS_DOWNLOAD_TIMEOUT_SECONDS must be positive"
            )
        browser_engine = os.getenv(
            "KDOCS_BROWSER_ENGINE", "playwright_chromium"
        ).strip().lower()
        if browser_engine not in {"playwright_chromium", "edge"}:
            raise ConfigurationError(
                "KDOCS_BROWSER_ENGINE must be playwright_chromium or edge"
            )
        try:
            start_year = int(os.getenv("SALES_PLAN_START_YEAR", "2026"))
            department1_start_year = int(os.getenv("DEPARTMENT1_SALES_PLAN_START_YEAR", "2026"))
        except ValueError as exc:
            raise ConfigurationError("Sales plan start years must be integers") from exc
        if not (1900 <= start_year <= 9998 and 1900 <= department1_start_year <= 9998):
            raise ConfigurationError("Sales plan start years must be between 1900 and 9998")
        return cls(
            sales_plan_start_year=start_year,
            department1_sales_plan_start_year=department1_start_year,
            saihe_base_url=os.environ["SAIHE_BASE_URL"].strip().rstrip("/"),
            saihe_customer_id=customer_id,
            saihe_client_id=os.environ["SAIHE_CLIENT_ID"].strip(),
            saihe_client_secret=os.environ["SAIHE_CLIENT_SECRET"].strip(),
            feishu_webhook_url=os.environ["FEISHU_WEBHOOK_URL"].strip(),
            feishu_app_id=os.environ["FEISHU_APP_ID"].strip(),
            feishu_app_secret=os.environ["FEISHU_APP_SECRET"].strip(),
            feishu_folder_token=os.environ["FEISHU_FOLDER_TOKEN"].strip(),
            sales_plan_source=os.environ["SALES_PLAN_SOURCE"].strip().lower(),
            sales_plan_file_path=Path(os.environ["SALES_PLAN_FILE_PATH"].strip()),
            state_db_path=Path(os.getenv("STATE_DB_PATH", "data/inventory_alert.db")),
            timezone=os.getenv("TIMEZONE", "Asia/Shanghai").strip(),
            feishu_notification_test_operator=os.getenv(
                "FEISHU_NOTIFICATION_TEST_OPERATOR", ""
            ).strip(),
            kdocs_share_url=os.getenv("KDOCS_SHARE_URL", "").strip(),
            kdocs_edge_path=Path(os.getenv(
                "KDOCS_EDGE_PATH",
                r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            ).strip()),
            kdocs_profile_dir=Path(os.getenv(
                "KDOCS_PROFILE_DIR",
                str(Path(os.getenv("LOCALAPPDATA", ".")) / "InventoryAlert" / "KDocsProfile"),
            ).strip()),
            sales_plan_sync_receipt_path=Path(os.getenv(
                "SALES_PLAN_SYNC_RECEIPT_PATH",
                "data/sales_plan_sync.json",
            ).strip()),
            kdocs_download_timeout_seconds=download_timeout,
            kdocs_browser_headless=_env_bool("KDOCS_BROWSER_HEADLESS", "true"),
            kdocs_browser_engine=browser_engine,
            aida_sales_base_url=os.getenv(
                "AIDA_SALES_BASE_URL",
                "https://aida-new.irobotbox.com",
            ).strip().rstrip("/"),
            aida_sales_token=os.environ["AIDA_SALES_TOKEN"].strip(),
            aida_sales_user_id=aida_sales_user_id,
            aida_sales_batch_size=aida_sales_batch_size,
            department1_sales_plan_file_path=Path(
                os.environ[
                    "DEPARTMENT1_SALES_PLAN_FILE_PATH"
                ].strip()
            ),
            department1_kdocs_share_url=os.getenv(
                "DEPARTMENT1_KDOCS_SHARE_URL", ""
            ).strip(),
            department1_sales_plan_sync_receipt_path=Path(os.getenv(
                "DEPARTMENT1_SALES_PLAN_SYNC_RECEIPT_PATH",
                "data/department1_sales_plan_sync.json",
            ).strip()),
            tail_takeover_file_path=Path(os.getenv(
                "TAIL_TAKEOVER_FILE_PATH",
                "data/尾部接管产品.csv",
            ).strip()),
            sku_mapping_file_path=Path(os.getenv(
                "SKU_MAPPING_FILE_PATH",
                "data/SKU映射.xlsx",
            ).strip()),
            jijia_base_url=os.getenv(
                "JIJIA_BASE_URL",
                "https://open.gerpgo.com",
            ).strip().rstrip("/"),
            jijia_app_id=os.environ["JIJIA_APP_ID"].strip(),
            jijia_app_key=os.environ["JIJIA_APP_KEY"].strip(),
            jijia_asin_batch_size=jijia_asin_batch_size,
            jijia_page_size=jijia_page_size,
            jijia_min_request_interval_seconds=jijia_interval,
        )
