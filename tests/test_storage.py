import os
import time

import pytest

import storage
from downloader import remove_leftovers
from storage import ActiveRegistry, StorageManager, directory_size

MB = 1024 * 1024


def make_dir(base, name, size=0, age_seconds=0):
    d = base / name
    d.mkdir()
    if size:
        (d / "video.mp4").write_bytes(b"x" * size)
    if age_seconds:
        past = time.time() - age_seconds
        os.utime(d, (past, past))
    return d


def manager(base, max_mb=100, min_free_mb=0, stale_minutes=30):
    return StorageManager(base, max_mb * MB, min_free_mb * MB, stale_minutes * 60, ActiveRegistry())


def test_directory_size(tmp_path):
    d = make_dir(tmp_path, "job_a", 1000)
    (d / "sub").mkdir()
    (d / "sub" / "frag.part").write_bytes(b"y" * 500)
    assert directory_size(d) == 1500
    assert directory_size(tmp_path / "missing") == 0


def test_stale_removed_but_active_protected(tmp_path):
    old_inactive = make_dir(tmp_path, "job_old", 10, age_seconds=3600)
    old_active = make_dir(tmp_path, "job_active", 10, age_seconds=3600)
    fresh = make_dir(tmp_path, "job_fresh", 10)
    m = manager(tmp_path)
    m.registry.register("active", old_active)
    removed = m.cleanup_stale()
    assert removed == 1
    assert not old_inactive.exists()
    assert old_active.exists()
    assert fresh.exists()


def test_stale_partial_files_and_fragments_removed(tmp_path):
    d = make_dir(tmp_path, "job_crashed", age_seconds=7200)
    (d / "video.mp4.part").write_bytes(b"x" * 100)
    (d / "video.mp4.ytdl").write_bytes(b"x")
    (d / "video.mp4.part-Frag12").write_bytes(b"x")
    past = time.time() - 7200
    os.utime(d, (past, past))
    m = manager(tmp_path)
    assert m.cleanup_stale() == 1
    assert not d.exists()


def test_startup_cleanup_removes_all_inactive(tmp_path):
    a = make_dir(tmp_path, "job_a", 10)
    b = make_dir(tmp_path, "thumb_b", 10)
    active = make_dir(tmp_path, "job_active", 10)
    m = manager(tmp_path)
    m.registry.register("active", active)
    assert m.cleanup_all_inactive() == 2
    assert not a.exists() and not b.exists()
    assert active.exists()


def test_registry_protects_children(tmp_path):
    active = make_dir(tmp_path, "job_active")
    reg = ActiveRegistry()
    reg.register("j", active)
    assert reg.is_active(active)
    assert reg.is_active(active / "file.part")
    assert not reg.is_active(tmp_path / "job_other")
    reg.unregister(active)
    assert not reg.is_active(active)


def test_storage_cap_enforced_oldest_inactive_first(tmp_path):
    oldest = make_dir(tmp_path, "old1", 4 * MB, age_seconds=600)
    newer = make_dir(tmp_path, "old2", 4 * MB, age_seconds=300)
    active = make_dir(tmp_path, "active", 4 * MB, age_seconds=900)
    m = manager(tmp_path, max_mb=9)
    m.registry.register("active", active)
    removed = m.enforce_cap()
    assert removed == 1
    assert not oldest.exists()
    assert newer.exists()
    assert active.exists()
    assert m.usage_bytes() <= 9 * MB


def test_check_before_download_respects_cap(tmp_path):
    make_dir(tmp_path, "existing", 8 * MB)
    m = manager(tmp_path, max_mb=10)
    # Needs about 2 x 3 MB = 6 MB, 8 + 6 > 10 -> refused.
    decision = m.check_before_download(3 * MB, fallback_bytes=49 * MB)
    assert not decision.allowed
    assert "storage is currently full" in decision.reason
    # Small file fits.
    assert m.check_before_download(512 * 1024, fallback_bytes=49 * MB).allowed


def test_check_before_download_refuses_when_file_alone_exceeds_cap(tmp_path):
    m = manager(tmp_path, max_mb=50)
    decision = m.check_before_download(40 * MB, fallback_bytes=49 * MB)
    assert not decision.allowed
    assert "storage limit" in decision.reason


def test_unknown_size_uses_fallback(tmp_path):
    m = manager(tmp_path, max_mb=60)
    assert m.check_before_download(None, fallback_bytes=49 * MB).allowed
    m2 = manager(tmp_path, max_mb=40)
    assert not m2.check_before_download(None, fallback_bytes=49 * MB).allowed


def test_low_disk_space_refused(tmp_path, monkeypatch):
    m = manager(tmp_path, max_mb=1000, min_free_mb=200)
    monkeypatch.setattr(storage, "free_disk_bytes", lambda p: 210 * MB)
    decision = m.check_before_download(10 * MB, fallback_bytes=49 * MB)
    assert not decision.allowed
    assert "disk space" in decision.reason
    monkeypatch.setattr(storage, "free_disk_bytes", lambda p: 5000 * MB)
    assert m.check_before_download(10 * MB, fallback_bytes=49 * MB).allowed


def test_job_budget(tmp_path):
    job = make_dir(tmp_path, "job_1", 1 * MB)
    make_dir(tmp_path, "job_2", 3 * MB)
    m = manager(tmp_path, max_mb=10)
    assert m.job_budget_bytes(job) == 7 * MB


def test_remove_leftovers(tmp_path):
    d = tmp_path / "job"
    d.mkdir()
    (d / "a.mp4.part").write_bytes(b"x")
    (d / "a.f137.mp4.ytdl").write_bytes(b"x")
    (d / "a.mp4.part-Frag3").write_bytes(b"x")
    (d / "a.webm").write_bytes(b"x")
    final = d / "a.mp4"
    final.write_bytes(b"x")
    removed = remove_leftovers(d, keep=final)
    assert removed == 4
    assert final.exists()
    assert sorted(p.name for p in d.iterdir()) == ["a.mp4"]
