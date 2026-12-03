from __future__ import annotations

import pytest


@pytest.fixture
def valid_env(monkeypatch: pytest.MonkeyPatch) -> None:
    values = {
        "SAIHE_BASE_URL": "https://erpopenplatform.irobotbox.com/",
        "SAIHE_CUSTOMER_ID": "1536",
        "SAIHE_CLIENT_ID": "client-id",
        "SAIHE_CLIENT_SECRET": "client-secret",
        "AIDA_SALES_BASE_URL": "https://aida-new.irobotbox.com/",
        "AIDA_SALES_TOKEN": "aida-token",
        "AIDA_SALES_USER_ID": "1124",
        "DEPARTMENT1_SALES_PLAN_FILE_PATH": "data/europe.xlsx",
        "JIJIA_BASE_URL": "https://open.gerpgo.com/",
        "JIJIA_APP_ID": "jijia-app-id",
        "JIJIA_APP_KEY": "jijia-app-key",
        "FEISHU_WEBHOOK_URL": "https://example.test/feishu",
        "FEISHU_APP_ID": "cli_test",
        "FEISHU_APP_SECRET": "feishu-app-secret",
        "FEISHU_FOLDER_TOKEN": "folder-token",
        "SALES_PLAN_SOURCE": "xlsx",
        "SALES_PLAN_FILE_PATH": "plan.xlsx",
        "KDOCS_SHARE_URL": "https://www.kdocs.cn/l/example",
        "DEPARTMENT1_KDOCS_SHARE_URL": (
            "https://www.kdocs.cn/l/cgTeXrcwOwIj"
        ),
        "KDOCS_EDGE_PATH": r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        "KDOCS_PROFILE_DIR": r"C:\Users\tester\AppData\Local\InventoryAlert\KDocsProfile",
        "SALES_PLAN_SYNC_RECEIPT_PATH": "data/sales_plan_sync.json",
        "DEPARTMENT1_SALES_PLAN_SYNC_RECEIPT_PATH": (
            "data/department1_sales_plan_sync.json"
        ),
        "TAIL_TAKEOVER_FILE_PATH": "data/尾部接管产品.csv",
        "KDOCS_DOWNLOAD_TIMEOUT_SECONDS": "900",
        "KDOCS_BROWSER_HEADLESS": "true",
        "KDOCS_BROWSER_ENGINE": "playwright_chromium",
        "TIMEZONE": "Asia/Shanghai",
    }
    for name, value in values.items():
        monkeypatch.setenv(name, value)


def test_settings_requires_secrets(
    monkeypatch: pytest.MonkeyPatch, valid_env: None
) -> None:
    from app.config import ConfigurationError, Settings

    monkeypatch.setenv("SAIHE_CLIENT_SECRET", "")

    with pytest.raises(ConfigurationError, match="SAIHE_CLIENT_SECRET"):
        Settings.from_env()


def test_settings_loads_customer_and_schedule(valid_env: None) -> None:
    from app.config import Settings

    value = Settings.from_env()

    assert value.saihe_base_url == "https://erpopenplatform.irobotbox.com"
    assert value.saihe_customer_id == 1536
    assert value.aida_sales_base_url == "https://aida-new.irobotbox.com"
    assert value.aida_sales_user_id == 1124
    assert value.aida_sales_batch_size == 200
    assert value.department1_sales_plan_file_path.as_posix() == "data/europe.xlsx"
    assert value.jijia_base_url == "https://open.gerpgo.com"
    assert value.jijia_asin_batch_size == 20
    assert value.jijia_page_size == 100
    assert value.jijia_min_request_interval_seconds == 5.0
    assert value.feishu_app_id == "cli_test"
    assert value.feishu_folder_token == "folder-token"
    assert value.timezone == "Asia/Shanghai"
    assert value.kdocs_share_url == "https://www.kdocs.cn/l/example"

    assert value.department1_kdocs_share_url == (
        "https://www.kdocs.cn/l/cgTeXrcwOwIj"
    )
    assert value.kdocs_download_timeout_seconds == 900
    assert value.kdocs_browser_headless is True
    assert value.kdocs_browser_engine == "playwright_chromium"
    assert value.sales_plan_sync_receipt_path.as_posix() == "data/sales_plan_sync.json"
    assert value.department1_sales_plan_sync_receipt_path.as_posix() == (
        "data/department1_sales_plan_sync.json"
    )
    assert value.tail_takeover_file_path.as_posix() == "data/尾部接管产品.csv"
    assert value.sku_mapping_file_path.as_posix() == "data/SKU映射.xlsx"


def test_source_start_years_are_configurable(valid_env, monkeypatch):
    from app.config import Settings
    monkeypatch.setenv("SALES_PLAN_START_YEAR", "2027")
    monkeypatch.setenv("DEPARTMENT1_SALES_PLAN_START_YEAR", "2025")
    settings = Settings.from_env()
    assert settings.sales_plan_start_year == 2027
    assert settings.department1_sales_plan_start_year == 2025


@pytest.mark.parametrize("value", ["bad", "0", "10000"])
def test_invalid_source_start_year_fails_configuration(valid_env, monkeypatch, value):
    from app.config import Settings, ConfigurationError
    monkeypatch.setenv("SALES_PLAN_START_YEAR", value)
    with pytest.raises(ConfigurationError, match="start years"):
        Settings.from_env()


def test_settings_rejects_unknown_browser_engine(
    monkeypatch: pytest.MonkeyPatch, valid_env: None
) -> None:
    from app.config import ConfigurationError, Settings

    monkeypatch.setenv("KDOCS_BROWSER_ENGINE", "system_default")

    with pytest.raises(ConfigurationError, match="KDOCS_BROWSER_ENGINE"):
        Settings.from_env()


def test_settings_loads_optional_tail_takeover_path(
    monkeypatch: pytest.MonkeyPatch, valid_env: None
) -> None:
    from app.config import Settings

    monkeypatch.setenv("TAIL_TAKEOVER_FILE_PATH", "data/custom-takeover.csv")

    assert Settings.from_env().tail_takeover_file_path.as_posix() == (
        "data/custom-takeover.csv"
    )


def test_browser_source_requires_both_kdocs_links(
    monkeypatch: pytest.MonkeyPatch, valid_env: None
) -> None:
    from app.config import ConfigurationError, Settings

    monkeypatch.setenv("SALES_PLAN_SOURCE", "kdocs_browser")
    monkeypatch.setenv("DEPARTMENT1_KDOCS_SHARE_URL", "")

    with pytest.raises(
        ConfigurationError,
        match="DEPARTMENT1_KDOCS_SHARE_URL",
    ):
        Settings.from_env()


def test_settings_repr_hides_secrets(valid_env: None) -> None:
    from app.config import Settings

    rendered = repr(Settings.from_env())

    assert "client-secret" not in rendered
    assert "aida-token" not in rendered
    assert "jijia-app-key" not in rendered
    assert "feishu-app-secret" not in rendered
    assert "folder-token" not in rendered
    assert "https://example.test/feishu" not in rendered


def test_settings_loads_optional_notification_test_operator(
    monkeypatch: pytest.MonkeyPatch, valid_env: None
) -> None:
    from app.config import Settings

    monkeypatch.setenv("FEISHU_NOTIFICATION_TEST_OPERATOR", "  董婧  ")

    assert Settings.from_env().feishu_notification_test_operator == "董婧"


def test_notification_test_operator_defaults_to_empty(
    monkeypatch: pytest.MonkeyPatch, valid_env: None
) -> None:
    import app.config

    monkeypatch.setattr(app.config, "load_dotenv", lambda: None)

    monkeypatch.delenv("FEISHU_NOTIFICATION_TEST_OPERATOR", raising=False)

    assert app.config.Settings.from_env().feishu_notification_test_operator == ""


def test_settings_requires_aida_sales_token(
    monkeypatch: pytest.MonkeyPatch, valid_env: None
) -> None:
    from app.config import ConfigurationError, Settings

    monkeypatch.setenv("AIDA_SALES_TOKEN", "")

    with pytest.raises(ConfigurationError, match="AIDA_SALES_TOKEN"):
        Settings.from_env()


def test_settings_rejects_non_integer_aida_user_id(
    monkeypatch: pytest.MonkeyPatch, valid_env: None
) -> None:
    from app.config import ConfigurationError, Settings

    monkeypatch.setenv("AIDA_SALES_USER_ID", "not-an-integer")

    with pytest.raises(ConfigurationError, match="AIDA_SALES_USER_ID"):
        Settings.from_env()


def test_settings_loads_custom_aida_sales_batch_size(
    monkeypatch: pytest.MonkeyPatch, valid_env: None
) -> None:
    from app.config import Settings

    monkeypatch.setenv("AIDA_SALES_BATCH_SIZE", "50")

    assert Settings.from_env().aida_sales_batch_size == 50


@pytest.mark.parametrize("value", ["0", "-1", "not-an-integer"])
def test_settings_rejects_invalid_aida_sales_batch_size(
    monkeypatch: pytest.MonkeyPatch, valid_env: None, value: str
) -> None:
    from app.config import ConfigurationError, Settings

    monkeypatch.setenv("AIDA_SALES_BATCH_SIZE", value)

    with pytest.raises(ConfigurationError, match="AIDA_SALES_BATCH_SIZE"):
        Settings.from_env()


def test_settings_rejects_invalid_browser_boolean(
    monkeypatch: pytest.MonkeyPatch, valid_env: None
) -> None:
    from app.config import ConfigurationError, Settings

    monkeypatch.setenv("KDOCS_BROWSER_HEADLESS", "sometimes")

    with pytest.raises(ConfigurationError, match="KDOCS_BROWSER_HEADLESS"):
        Settings.from_env()
