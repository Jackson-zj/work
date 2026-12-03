from datetime import UTC, datetime
import os
from pathlib import Path
import subprocess

import pytest


NOW = datetime(2026, 7, 24, 9, tzinfo=UTC)


def seed_audit(path):
    from app.state_store import NotificationDelivery, StateStore

    store = StateStore(path)
    old_run = store.start_run(NOW)
    store.create_notification_deliveries((
        NotificationDelivery(
            old_run,
            "旧运营",
            "ou-old",
            1,
            "SENT",
            "om-old",
            attempted_at=NOW.isoformat(),
        ),
    ))
    new_run = store.start_run(NOW)
    store.create_notification_deliveries((
        NotificationDelivery(
            new_run,
            "董婧",
            "ou-dong",
            8,
            "SENT",
            "om-new",
            attempted_at=NOW.isoformat(),
        ),
        NotificationDelivery(
            new_run,
            "张三",
            "ou-zhang",
            5,
            "FAILED",
            http_status=400,
            error_code="230013",
            attempted_at=NOW.isoformat(),
        ),
        NotificationDelivery(
            new_run,
            "李四",
            "ou-li",
            3,
            "PLANNED",
        ),
    ))
    return old_run, new_run


def test_loads_latest_or_explicit_audit_without_writing(tmp_path):
    from app.notification_audit import load_notification_audit

    path = tmp_path / "state.db"
    old_run, new_run = seed_audit(path)
    before = path.stat().st_mtime_ns

    latest = load_notification_audit(path)
    old = load_notification_audit(path, old_run)

    assert latest.run_id == new_run
    assert old.run_id == old_run
    assert path.stat().st_mtime_ns == before


def test_query_output_hides_open_id_and_labels_planned_unknown(tmp_path):
    from app.notification_audit import (
        format_notification_audit,
        load_notification_audit,
    )

    path = tmp_path / "state.db"
    seed_audit(path)

    text = format_notification_audit(
        load_notification_audit(path)
    )

    assert "董婧" in text
    assert "张三" in text
    assert "结果未知" in text
    assert "400" in text
    assert "230013" in text
    assert "om-new" in text
    assert "ou-dong" not in text
    assert "ou-zhang" not in text


def test_missing_audit_raises_clear_error(tmp_path):
    from app.notification_audit import (
        NotificationAuditNotFound,
        load_notification_audit,
    )
    from app.state_store import StateStore

    path = tmp_path / "state.db"
    StateStore(path)

    with pytest.raises(NotificationAuditNotFound):
        load_notification_audit(path)


def test_cli_reads_state_path_and_returns_nonzero_for_missing_audit(
    tmp_path, monkeypatch, capsys
):
    from app.notification_audit import main
    from app.state_store import StateStore

    path = tmp_path / "state.db"
    StateStore(path)
    monkeypatch.setenv("STATE_DB_PATH", str(path))

    assert main([]) == 1
    assert "未找到" in capsys.readouterr().err


def test_powershell_wrapper_emits_utf8_and_hides_open_id(tmp_path):
    path = tmp_path / "state.db"
    seed_audit(path)
    project_root = Path(__file__).parents[1]
    environment = os.environ.copy()
    environment["STATE_DB_PATH"] = str(path)
    environment.pop("PYTHONIOENCODING", None)
    environment.pop("PYTHONUTF8", None)

    result = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(
                project_root
                / "scripts"
                / "show_notification_audit.ps1"
            ),
        ],
        cwd=project_root,
        env=environment,
        capture_output=True,
        encoding="utf-8",
        check=False,
    )

    assert result.returncode == 0
    assert "董婧" in result.stdout
    assert "结果未知" in result.stdout
    assert "ou-dong" not in result.stdout
