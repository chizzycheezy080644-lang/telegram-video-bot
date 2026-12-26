import os
import time

from downloader import cleanup_dir, cleanup_stale


def test_cleanup_dir(tmp_path):
    d = tmp_path / "job"
    d.mkdir()
    (d / "file.mp4").write_bytes(b"x")
    cleanup_dir(d)
    assert not d.exists()


def test_cleanup_stale(tmp_path):
    old = tmp_path / "old"
    old.mkdir()
    (old / "a.part").write_bytes(b"x")
    fresh = tmp_path / "fresh"
    fresh.mkdir()
    active = tmp_path / "active"
    active.mkdir()
    past = time.time() - 7200
    os.utime(old, (past, past))
    os.utime(active, (past, past))
    removed = cleanup_stale(tmp_path, 3600, {active.resolve()})
    assert removed == 1
    assert not old.exists()
    assert fresh.exists()
    assert active.exists()
