import os
import time

import realtybot.pipeline as pipeline


def test_lock_blocks_second_cycle(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, "LOCK_FILE", tmp_path / "cycle.lock")

    assert pipeline.acquire_lock() is True
    assert pipeline.cycle_running() is True
    assert pipeline.acquire_lock() is False

    pipeline.release_lock()
    assert pipeline.cycle_running() is False


def test_stale_lock_is_ignored(tmp_path, monkeypatch):
    lock = tmp_path / "cycle.lock"
    monkeypatch.setattr(pipeline, "LOCK_FILE", lock)
    lock.write_text("pid=1", encoding="utf-8")

    old = time.time() - 40 * 60
    os.utime(lock, (old, old))

    assert pipeline.cycle_running() is False
    assert pipeline.acquire_lock() is True


def test_no_lock_file_means_not_running(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, "LOCK_FILE", tmp_path / "missing.lock")
    assert pipeline.cycle_running() is False
