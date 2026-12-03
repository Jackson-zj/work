from dataclasses import replace
import sqlite3

import pytest

from app.state_store import NotificationDelivery, StateStore
from test_multi_department import (
    NOW, Reader, ShortageSaihe, Overseas, Aida, Jijia,
    CapturingBase, CapturingDirectory, Notifier,
)


def test_scoped_deliveries_isolate_status_and_reject_same_scope(tmp_path):
    store = StateStore(tmp_path / 'state.db')
    run = store.start_run(NOW)
    a = NotificationDelivery(run, 'operator', 'ou-shared', 3, 'PLANNED',
                             delivery_scope='department2')
    b = replace(a, delivery_scope='department1', pending_count=5)
    store.create_notification_deliveries((a, b))
    store.mark_notification_sent(run, 'ou-shared', 'om-two', NOW,
                                 delivery_scope='department2')
    store.mark_notification_failed(run, 'ou-shared', 400, 'failed', NOW,
                                   delivery_scope='department1')
    rows = {r.delivery_scope: r for r in store.get_notification_deliveries(run)}
    assert (rows['department2'].status, rows['department2'].message_id) == ('SENT', 'om-two')
    assert (rows['department1'].status, rows['department1'].error_code) == ('FAILED', 'failed')
    with pytest.raises(sqlite3.IntegrityError):
        store.create_notification_deliveries((a,))


def seed_old_database(path):
    with sqlite3.connect(path) as c:
        c.executescript('''
            CREATE TABLE task_run (id INTEGER PRIMARY KEY AUTOINCREMENT,
                started_at TEXT NOT NULL, finished_at TEXT, succeeded INTEGER, summary TEXT);
            INSERT INTO task_run(id, started_at) VALUES (1, '2026-07-31T00:00:00+00:00');
            CREATE TABLE notification_delivery (
                run_id INTEGER NOT NULL, operator_name TEXT NOT NULL,
                operator_open_id TEXT NOT NULL, pending_count INTEGER NOT NULL CHECK(pending_count > 0),
                status TEXT NOT NULL CHECK(status IN ('PLANNED','SENT','FAILED','SKIPPED_TEST_MODE')),
                message_id TEXT, http_status INTEGER, error_code TEXT, attempted_at TEXT,
                PRIMARY KEY(run_id, operator_open_id), FOREIGN KEY(run_id) REFERENCES task_run(id));
            INSERT INTO notification_delivery VALUES (1,'old','ou-old',7,'SENT','om-old',NULL,NULL,'2026-07-31T00:00:00+00:00');
        ''')


def test_old_audit_is_readonly_and_migration_preserves_history(tmp_path):
    from app.notification_audit import load_notification_audit, format_notification_audit
    path = tmp_path / 'old.db'
    seed_old_database(path)
    before = path.read_bytes()
    old = load_notification_audit(path)
    assert path.read_bytes() == before
    assert old.deliveries[0].delivery_scope == 'legacy'
    StateStore(path)
    store = StateStore(path)
    assert store.get_notification_deliveries(1) == old.deliveries
    store.create_notification_deliveries((replace(old.deliveries[0], delivery_scope='department1'),))
    audit = load_notification_audit(path)
    assert len(audit.deliveries) == 2
    text = format_notification_audit(audit)
    assert '一部' in text and '历史/单部门' in text
    with pytest.raises(sqlite3.IntegrityError):
        store.create_notification_deliveries((replace(old.deliveries[0], run_id=999),))


def test_migration_failure_rolls_back_original_table(tmp_path, monkeypatch):
    from app.notification_audit import load_notification_audit

    path = tmp_path / 'old.db'
    seed_old_database(path)
    before = load_notification_audit(path)

    class FailRename(sqlite3.Connection):
        def execute(self, sql, *args, **kwargs):
            if sql.startswith('ALTER TABLE notification_delivery_scoped'):
                raise sqlite3.OperationalError('injected migration failure')
            return super().execute(sql, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(StateStore, '_connect', lambda self: sqlite3.connect(self.path, factory=FailRename))
        with pytest.raises(sqlite3.OperationalError, match='injected migration failure'):
            StateStore(path)

    assert load_notification_audit(path) == before
    with sqlite3.connect(path) as connection:
        assert 'delivery_scope' not in {r[1] for r in connection.execute('PRAGMA table_info(notification_delivery)')}
        assert connection.execute("SELECT name FROM sqlite_master WHERE name='notification_delivery_scoped'").fetchall() == []
    assert StateStore(path).get_notification_deliveries(1) == before.deliveries


@pytest.mark.parametrize('takeover,fail_send', [(False, False), (True, False), (False, True)])
def test_cross_department_recipient_and_takeover(tmp_path, monkeypatch, takeover, fail_send):
    from app.config import Settings
    from app.inventory_sync import RemoteAlertRecord, to_jsonable
    from app.multi_department import run_multi_department
    from app.notifier import build_task_failure_card

    class SharedReader(Reader):
        def load_source(self, path, source):
            rows, issues = super().load_source(path, source)
            return [replace(r, operator='shared') for r in rows], issues

    class RoundtripBase(CapturingBase):
        def __init__(self):
            super().__init__()
            self.records = {}

        def apply_inventory_sync(self, metadata, plan):
            super().apply_inventory_sync(metadata, plan)
            self.records[metadata.table_id] = [
                RemoteAlertRecord(str(i), to_jsonable(f)) for i, f in enumerate(plan.creates)]

        def list_inventory_records(self, metadata):
            return self.records.get(metadata.table_id, [])

    class Capture(Notifier):
        def __init__(self):
            super().__init__()
            self.direct = []
            self.cards = []

        def send_pending_inventory(self, who, count, url):
            if fail_send:
                raise RuntimeError('send unavailable')
            self.direct.append(('department2', who, count))
            return 'om-two'

        def send_department1_pending(self, who, de, uk, url):
            self.direct.append(('department1', who, de, uk))
            return 'om-one'

        def send_tail_takeover_pending(self, who, us, de, uk, url):
            self.direct.append(('tail_takeover', who, us, de, uk))
            return 'om-tail'

        def send_task_failure(self, message, **kwargs):
            self.cards.append(build_task_failure_card(message, **kwargs))
            self.failures.append(message)

    monkeypatch.setattr('app.multi_department.load_tail_takeover_asins',
                        lambda _: frozenset({'US-ASIN', 'DE-ASIN', 'UK-ASIN'}) if takeover else frozenset())
    monkeypatch.setattr('app.multi_department.load_sku_mapping', lambda _: {})
    settings = Settings('https://saihe.test', 1536, 'id', 'secret', 'https://feishu.test/hook',
                        state_db_path=tmp_path / 'state.db')
    store, base, notifier = StateStore(settings.state_db_path), RoundtripBase(), Capture()
    result = run_multi_department(settings, NOW, reader=SharedReader(), saihe=ShortageSaihe(),
        overseas=Overseas(), aida=Aida(), jijia=Jijia(), notifier=notifier,
        store=store, base_client=base, directory_client=CapturingDirectory())
    assert len(base.plans) == 3
    if fail_send:
        assert not result.succeeded
        assert '多维表格已同步' in notifier.cards[0]['body']['elements'][0]['content']
        return
    assert result.succeeded, notifier.failures
    rows = store.get_notification_deliveries(1)
    if takeover:
        tail = [call for call in notifier.direct if call[1] == 'ou-张京涛']
        assert tail == [('tail_takeover', 'ou-张京涛', 1, 1, 1)]
        tail_rows = [r for r in rows if r.operator_name == '张京涛']
        assert len(tail_rows) == 1
        assert (tail_rows[0].delivery_scope, tail_rows[0].pending_count, tail_rows[0].status) == ('tail_takeover', 3, 'SENT')
    else:
        assert notifier.direct == [('department2', 'ou-shared', 1), ('department1', 'ou-shared', 1, 1)]
        assert {(r.delivery_scope, r.pending_count, r.message_id) for r in rows} == {
            ('department2', 1, 'om-two'), ('department1', 2, 'om-one')}
