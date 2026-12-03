from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml
from dotenv import load_dotenv


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class SaiheConfig:
    base_url: str
    client_id: str
    client_secret: str
    customer_id: int
    warehouse_id: str
    stock_order_type: int
    connect_timeout: float
    read_timeout: float
    retry_count: int
    sku_batch_size: int


@dataclass(frozen=True)
class FeishuConfig:
    app_id: str
    app_secret: str
    webhook_url: str
    owner_open_id: str


@dataclass(frozen=True)
class RuntimeConfig:
    project_dir: Path
    initial_sync_date: date
    timezone: ZoneInfo


@dataclass(frozen=True)
class NotificationConfig:
    mode: str
    test_open_ids: tuple[str, ...]


@dataclass(frozen=True)
class AppConfig:
    saihe: SaiheConfig
    feishu: FeishuConfig
    runtime: RuntimeConfig
    operator_open_ids: dict[str, str]
    notification: NotificationConfig

    @classmethod
    def load(cls, project_dir: Path, *, initialization: bool = False) -> "AppConfig":
        project_dir = project_dir.resolve()
        load_dotenv(project_dir / ".env")
        config_path = project_dir / "config.yaml"
        if not config_path.exists():
            raise ConfigError(f"missing configuration: {config_path}")
        raw = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
        if raw.get("customer_id") != 1536:
            raise ConfigError("customer_id must be 1536")
        if str(raw.get("warehouse_id")) != "275":
            raise ConfigError('warehouse_id must be "275"')
        if raw.get("stock_order_type") != 1:
            raise ConfigError("stock_order_type must be 1")
        notification_raw = raw.get("notification") or {}
        if not isinstance(notification_raw, dict):
            raise ConfigError("notification must be a mapping")
        notification_mode = str(notification_raw.get("mode", "disabled")).strip()
        if notification_mode not in {"production", "disabled", "test"}:
            raise ConfigError("notification.mode must be production, disabled, or test")
        test_ids_raw = notification_raw.get("test_open_ids") or []
        if not isinstance(test_ids_raw, list):
            raise ConfigError("notification.test_open_ids must be a list")
        test_open_ids = tuple(dict.fromkeys(str(value).strip() for value in test_ids_raw))
        if notification_mode == "test" and (
            not test_open_ids or any(not value.startswith("ou_") for value in test_open_ids)
        ):
            raise ConfigError("notification.test_open_ids must contain valid open_ids in test mode")
        operators_raw = raw.get("operators") or {}
        if not isinstance(operators_raw, dict):
            raise ConfigError("operators must be a mapping")
        operator_open_ids = {
            str(name).strip(): str(open_id).strip()
            for name, open_id in operators_raw.items()
        }
        if any(
            not name or not open_id.startswith("ou_")
            for name, open_id in operator_open_ids.items()
        ):
            raise ConfigError("operators must map names to valid open_ids")
        all_names = [
            "SAIHE_BASE_URL", "SAIHE_CLIENT_ID", "SAIHE_CLIENT_SECRET", "FEISHU_APP_ID",
            "FEISHU_APP_SECRET", "FEISHU_WEBHOOK_URL", "FEISHU_OWNER_OPEN_ID",
        ]
        required = ["FEISHU_OWNER_OPEN_ID"] if initialization else all_names
        values: dict[str, str] = {}
        for name in all_names:
            value = os.getenv(name, "").strip()
            if name in required and not value:
                raise ConfigError(f"{name} is required")
            values[name] = value
        return cls(
            saihe=SaiheConfig(
                base_url=values["SAIHE_BASE_URL"].rstrip("/"),
                client_id=values["SAIHE_CLIENT_ID"],
                client_secret=values["SAIHE_CLIENT_SECRET"],
                customer_id=1536,
                warehouse_id="275",
                stock_order_type=1,
                connect_timeout=float(raw.get("connect_timeout", 5)),
                read_timeout=float(raw.get("read_timeout", 30)),
                retry_count=int(raw.get("retry_count", 2)),
                sku_batch_size=int(raw.get("sku_batch_size", 100)),
            ),
            feishu=FeishuConfig(
                app_id=values["FEISHU_APP_ID"], app_secret=values["FEISHU_APP_SECRET"],
                webhook_url=values["FEISHU_WEBHOOK_URL"], owner_open_id=values["FEISHU_OWNER_OPEN_ID"],
            ),
            runtime=RuntimeConfig(
                project_dir=project_dir,
                initial_sync_date=date.fromisoformat(str(raw.get("initial_sync_date"))),
                timezone=ZoneInfo(str(raw.get("timezone", "Asia/Shanghai"))),
            ),
            operator_open_ids=operator_open_ids,
            notification=NotificationConfig(notification_mode, test_open_ids),
        )
