from __future__ import annotations

import pytest


def test_sync_lock_rejects_second_holder(tmp_path):
    from app.sync_lock import SyncAlreadyRunning, exclusive_sync_lock

    lock_path = tmp_path / "sales-plan-sync.lock"
    with exclusive_sync_lock(lock_path):
        with pytest.raises(SyncAlreadyRunning):
            with exclusive_sync_lock(lock_path):
                pass


def test_sync_lock_can_be_reacquired_after_release(tmp_path):
    from app.sync_lock import exclusive_sync_lock

    lock_path = tmp_path / "sales-plan-sync.lock"
    with exclusive_sync_lock(lock_path):
        pass
    with exclusive_sync_lock(lock_path):
        pass
