import logging
from datetime import date, datetime
from io import StringIO
from logging.handlers import RotatingFileHandler
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

import arrival_notification.cli as cli
from arrival_notification.config import NotificationConfig
from arrival_notification.models import BaseRecord, FeishuResource, NotificationStats
from arrival_notification.reconcile import ChangeSet


def memory_logger():
    stream = StringIO()
    logger = logging.Logger("arrival-notification-test")
    logger.addHandler(logging.StreamHandler(stream))
    return logger, stream


def fake_config():
    return SimpleNamespace(
        runtime=SimpleNamespace(timezone=ZoneInfo("Asia/Shanghai"), initial_sync_date=date(2026, 7, 30)),
        notification=NotificationConfig("test", ("ou_secret",)),
        feishu=SimpleNamespace(owner_open_id="ou_secret", webhook_url="https://secret-webhook"),
        saihe=SimpleNamespace(client_secret="client-secret-value"),
        operator_open_ids={"A": "ou_a"},
    )


class FakeRepository:
    def initialize(self): pass
    def upsert_pending_orders(self, codes, discovered_at): self.imported = list(codes)
    def pending_order_codes(self): return [f"ORDER-{index}" for index in range(10)]
    def initialize_pending_operators(self, operators, excluded_codes):
        self.operator_initialization = (operators, excluded_codes)
        return len(operators), len(excluded_codes)


class FakeLark:
    def __init__(self, rows_by_call=None):
        self.rows_by_call = rows_by_call or [[]]
        self.list_calls = 0
        self.applied = None
        self.field_checks = 0
    def ensure_base(self, repo, owner_open_id):
        return FeishuResource("app", "table", "https://base")
    def ensure_composable_quantity_field(self, resource):
        self.field_checks += 1
    def list_records(self, resource):
        rows = self.rows_by_call[min(self.list_calls, len(self.rows_by_call) - 1)]
        self.list_calls += 1
        return rows
    def apply_changes(self, resource, changes, operator_open_ids):
        self.applied = changes
        self.operator_open_ids = operator_open_ids


def table_record(record_id, code):
    now = datetime(2026, 8, 5, 10)
    return BaseRecord(record_id, code, "", "A", now, now, "待处理")


def test_configure_logging_adds_console_and_rotating_file_handlers(tmp_path):
    logger = cli.configure_logging(tmp_path)
    try:
        logger_again = cli.configure_logging(tmp_path)
        file_handlers = [item for item in logger.handlers if isinstance(item, RotatingFileHandler)]
        stream_handlers = [item for item in logger.handlers
                           if isinstance(item, logging.StreamHandler)
                           and not isinstance(item, RotatingFileHandler)]

        assert logger_again is logger
        assert len(file_handlers) == 1
        assert len(stream_handlers) == 1
        assert file_handlers[0].baseFilename == str(tmp_path / "runtime" / "arrival-notification.log")
        assert file_handlers[0].maxBytes == 5 * 1024 * 1024
        assert file_handlers[0].backupCount == 3
        assert file_handlers[0].encoding.lower().replace("-", "") == "utf8"
    finally:
        for handler in list(logger.handlers):
            if getattr(handler, "_arrival_notification_handler", False):
                logger.removeHandler(handler)
                handler.close()
        logger.propagate = True


def test_execute_logs_run_stages_and_aggregate_counts(tmp_path, monkeypatch):
    source = tmp_path / "data" / "赛盒订单号去重汇总.xlsx"
    source.parent.mkdir(); source.touch()
    repo = FakeRepository()
    logger, stream = memory_logger()
    unique_rows = [table_record(f"rec_{index}", f"READY-{index}") for index in range(8)]
    duplicate_rows = [table_record("dup_0", "READY-0"), table_record("dup_1", "READY-1")]
    lark = FakeLark([[*unique_rows, *duplicate_rows], unique_rows])
    captured = {}
    monkeypatch.setattr(cli.AppConfig, "load", lambda *args, **kwargs: fake_config())
    monkeypatch.setattr(cli, "Repository", lambda path: repo)
    monkeypatch.setattr(cli, "read_initial_order_codes", lambda path: [f"INIT-{index}" for index in range(8)])
    monkeypatch.setattr(cli, "LarkCli", lambda executable: lark)
    monkeypatch.setattr(cli, "SaiheClient", lambda config: object())
    monkeypatch.setattr(cli, "sync_complete_days", lambda *args: 2)
    monkeypatch.setattr(cli, "reconcile_completed", lambda *args: [])
    def fake_evaluate(codes, saihe, allowed_operators):
        captured["allowed_operators"] = allowed_operators
        return {f"READY-{index}": object() for index in range(8)}
    monkeypatch.setattr(cli, "evaluate_pending_orders", fake_evaluate)
    def fake_plan(ready, existing, duplicates):
        captured["duplicate_ids"] = [row.record_id for row in duplicates]
        changed = table_record("rec_changed", "KEEP")
        return ChangeSet(
            [object()] * 8,
            [changed],
            list(duplicates),
            {"KEEP": ("订单备注",)},
        )
    def fake_notify(records, *args):
        captured["notification_rows"] = len(records)
        return NotificationStats(8, 3, 3, 3, 0, "test")
    monkeypatch.setattr(cli, "plan_base_changes", fake_plan)
    monkeypatch.setattr(cli, "notify_operators", fake_notify)
    monkeypatch.setattr(cli, "send_group_summary", lambda *args: None)

    assert cli.execute(tmp_path, logger=logger) == 0

    text = stream.getvalue()
    assert "Excel 初始订单读取完成 count=8" in text
    assert "历史订单同步完成 discovered=2" in text
    assert "待检查订单 count=10" in text
    assert "可组合订单 ready=8" in text
    assert "飞书记录读取 total=10" in text
    assert "重复订单 duplicate_orders=2 duplicate_records=2" in text
    assert "表格记录待更新 order_code=KEEP fields=订单备注" in text
    assert text.count("表格记录待更新") == 1
    assert "表格变更计划 create=8 update=1 delete=2" in text
    assert "提醒统计 total=8 operators=3 attempted=3 succeeded=3 failed=0" in text
    assert "群汇总发送完成" in text
    assert "执行成功 command=run" in text
    assert captured["duplicate_ids"] == ["dup_0", "dup_1"]
    assert captured["notification_rows"] == 8
    assert [row.record_id for row in lark.applied.delete] == ["dup_0", "dup_1"]
    assert lark.operator_open_ids == {"A": "ou_a"}
    assert lark.field_checks == 1
    assert captured["allowed_operators"] == {"A"}


def test_execute_init_logs_resource_and_skips_sync(tmp_path, monkeypatch):
    logger, stream = memory_logger()
    monkeypatch.setattr(cli.AppConfig, "load", lambda *args, **kwargs: fake_config())
    monkeypatch.setattr(cli, "Repository", lambda path: FakeRepository())
    monkeypatch.setattr(cli, "LarkCli", lambda executable: FakeLark())
    monkeypatch.setattr(cli, "sync_complete_days", lambda *args: pytest.fail("init must not sync orders"))

    assert cli.execute(tmp_path, initialize_only=True, logger=logger) == 0

    text = stream.getvalue()
    assert "飞书多维表格资源准备完成" in text
    assert "执行成功 command=init" in text
    assert "历史订单同步" not in text


def test_initialize_operators_backfills_and_excludes_without_lark(tmp_path, monkeypatch):
    repo = FakeRepository()
    repo.pending_order_codes = lambda: ["KEEP", "DROP"]
    logger, stream = memory_logger()

    class Saihe:
        def get_order(self, code):
            return SimpleNamespace(operator={"KEEP": "A", "DROP": "乔艳丽"}[code])

    monkeypatch.setattr(cli.AppConfig, "load", lambda *args, **kwargs: fake_config())
    monkeypatch.setattr(cli, "Repository", lambda path: repo)
    monkeypatch.setattr(cli, "SaiheClient", lambda config: Saihe())
    monkeypatch.setattr(
        cli, "LarkCli", lambda executable: pytest.fail("init-operators must not use Lark")
    )

    assert cli.initialize_operators(tmp_path, logger) == 0
    assert repo.operator_initialization == ({"KEEP": "A"}, ["DROP"])
    assert "updated=1 deleted=1" in stream.getvalue()


def test_initialize_operators_does_not_write_partial_results_on_detail_failure(tmp_path, monkeypatch):
    repo = FakeRepository()
    repo.pending_order_codes = lambda: ["KEEP", "FAIL"]

    class Saihe:
        def get_order(self, code):
            if code == "FAIL":
                raise RuntimeError("offline")
            return SimpleNamespace(operator="A")

    monkeypatch.setattr(cli.AppConfig, "load", lambda *args, **kwargs: fake_config())
    monkeypatch.setattr(cli, "Repository", lambda path: repo)
    monkeypatch.setattr(cli, "SaiheClient", lambda config: Saihe())

    with pytest.raises(RuntimeError, match="offline"):
        cli.initialize_operators(tmp_path, memory_logger()[0])
    assert not hasattr(repo, "operator_initialization")


def test_main_routes_init_operators_and_returns_one_on_failure(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(cli, "configure_logging", lambda project_dir: memory_logger()[0])
    monkeypatch.setattr(
        cli, "initialize_operators",
        lambda project_dir, logger: calls.append(project_dir) or (_ for _ in ()).throw(RuntimeError("offline")),
        raising=False,
    )
    monkeypatch.setattr(cli, "execute", lambda *args: pytest.fail("run/init path must not execute"))

    assert cli.main(["init-operators", "--project-dir", str(tmp_path)]) == 1
    assert calls == [tmp_path.resolve()]


def test_execute_logs_failing_stage_without_sensitive_configuration(tmp_path, monkeypatch):
    logger, stream = memory_logger()
    monkeypatch.setattr(cli.AppConfig, "load", lambda *args, **kwargs: fake_config())
    monkeypatch.setattr(cli, "Repository", lambda path: FakeRepository())
    monkeypatch.setattr(cli, "LarkCli", lambda executable: FakeLark())
    monkeypatch.setattr(cli, "SaiheClient", lambda config: object())
    monkeypatch.setattr(cli, "sync_complete_days", lambda *args: (_ for _ in ()).throw(RuntimeError("offline")))

    with pytest.raises(RuntimeError, match="offline"):
        cli.execute(tmp_path, logger=logger)

    text = stream.getvalue()
    assert "执行失败 stage=sync_orders" in text
    assert "offline" in text
    assert "Traceback" in text
    for secret in ("client-secret-value", "https://secret-webhook", "ou_secret"):
        assert secret not in text
