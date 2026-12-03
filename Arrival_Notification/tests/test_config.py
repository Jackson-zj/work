from pathlib import Path

import pytest

from arrival_notification.config import AppConfig, ConfigError


def write_config(path: Path, *, customer_id: int = 1536, notification: str = "") -> None:
    (path / "config.yaml").write_text(
        f"""customer_id: {customer_id}
warehouse_id: "275"
stock_order_type: 1
initial_sync_date: 2026-07-30
timezone: Asia/Shanghai
connect_timeout: 3
read_timeout: 10
retry_count: 2
sku_batch_size: 100
operators:
  张三: ou_operator
{notification}
""",
        encoding="utf-8",
    )


def set_env(monkeypatch: pytest.MonkeyPatch) -> None:
    values = {
        "SAIHE_BASE_URL": "https://example.invalid",
        "SAIHE_CLIENT_ID": "client-id",
        "SAIHE_CLIENT_SECRET": "client-secret",
        "FEISHU_APP_ID": "cli_a",
        "FEISHU_APP_SECRET": "app-secret",
        "FEISHU_WEBHOOK_URL": "https://example.invalid/webhook/token",
        "FEISHU_OWNER_OPEN_ID": "REPLACE_ME",
    }
    for key, value in values.items():
        monkeypatch.setenv(key, value)


def test_loads_fixed_values_and_mapping(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    write_config(tmp_path)
    set_env(monkeypatch)

    config = AppConfig.load(tmp_path)

    assert config.saihe.customer_id == 1536
    assert config.saihe.warehouse_id == "275"
    assert config.saihe.client_id == "client-id"
    assert config.saihe.client_secret == "client-secret"
    assert config.feishu.owner_open_id == "REPLACE_ME"
    assert config.operator_open_ids == {"张三": "ou_operator"}
    assert config.notification.mode == "disabled"
    assert config.notification.test_open_ids == ()


def test_rejects_changed_customer_id(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    write_config(tmp_path, customer_id=999)
    set_env(monkeypatch)

    with pytest.raises(ConfigError, match="customer_id must be 1536"):
        AppConfig.load(tmp_path)


def test_requires_all_secrets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    write_config(tmp_path)
    set_env(monkeypatch)
    monkeypatch.delenv("SAIHE_CLIENT_SECRET")

    with pytest.raises(ConfigError, match="SAIHE_CLIENT_SECRET is required"):
        AppConfig.load(tmp_path)


def test_initialization_does_not_require_saihe_or_webhook(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    write_config(tmp_path)
    for name in ("SAIHE_BASE_URL", "SAIHE_CLIENT_ID", "SAIHE_CLIENT_SECRET", "FEISHU_APP_ID", "FEISHU_APP_SECRET", "FEISHU_WEBHOOK_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("FEISHU_OWNER_OPEN_ID", "REPLACE_ME")

    config = AppConfig.load(tmp_path, initialization=True)

    assert config.feishu.owner_open_id == "REPLACE_ME"
    assert config.saihe.client_id == ""
    assert config.saihe.client_secret == ""


def test_loads_test_notification_and_deduplicates_ids(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    write_config(tmp_path, notification="""notification:
  mode: test
  test_open_ids:
    - ou_test
    - ou_test
""")
    set_env(monkeypatch)

    config = AppConfig.load(tmp_path)

    assert config.notification.mode == "test"
    assert config.notification.test_open_ids == ("ou_test",)


def test_rejects_invalid_notification_mode(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    write_config(tmp_path, notification="""notification:
  mode: preview
""")
    set_env(monkeypatch)

    with pytest.raises(ConfigError, match="notification.mode"):
        AppConfig.load(tmp_path)


@pytest.mark.parametrize("test_open_ids", ["[]", "[bad-id]"])
def test_rejects_invalid_test_recipients(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, test_open_ids: str
) -> None:
    write_config(tmp_path, notification=f"""notification:
  mode: test
  test_open_ids: {test_open_ids}
""")
    set_env(monkeypatch)

    with pytest.raises(ConfigError, match="notification.test_open_ids"):
        AppConfig.load(tmp_path)


@pytest.mark.parametrize("operator_value", ["", "user_123"])
def test_rejects_invalid_operator_open_ids(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, operator_value: str
) -> None:
    write_config(tmp_path)
    text = (tmp_path / "config.yaml").read_text(encoding="utf-8")
    (tmp_path / "config.yaml").write_text(
        text.replace("ou_operator", operator_value), encoding="utf-8"
    )
    set_env(monkeypatch)

    with pytest.raises(ConfigError, match="operators must map names to valid open_ids"):
        AppConfig.load(tmp_path)
