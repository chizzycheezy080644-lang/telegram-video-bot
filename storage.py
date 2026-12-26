"""Temporary storage management: active-job registry, usage/disk checks and cleanup."""
from __future__ import annotations

import logging
import os
import shutil
import threading
import time
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

MB = 1024 * 1024


def directory_size(path: Path) -> int:
    """Total size in bytes of all files under ``path`` (0 if missing)."""
    total = 0
    if not path.exists():
        return 0
    if path.is_file():
        try:
            return path.stat().st_size
        except OSError:
            return 0
    for root, _dirs, files in os.walk(path, onerror=lambda e: None):
        for name in files:
            try:
                total += os.lstat(os.path.join(root, name)).st_size
            except OSError:
                continue
    return total


def free_disk_bytes(path: Path) -> int:
    """Free bytes on the filesystem that holds ``path`` (checks the nearest existing parent)."""
    probe = path
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    return shutil.disk_usage(probe).free


def remove_path(path: Path) -> None:
    try:
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path, ignore_errors=True)
        else:
            path.unlink(missing_ok=True)
    except OSError as exc:
        logger.warning("Could not delete %s: %s", path, exc)


class ActiveRegistry:
    """Tracks temporary folders that belong to running jobs so cleaners never delete them."""

    def __init__(self) -> None:
        self._active: dict[Path, str] = {}
        self._lock = threading.Lock()

    def register(self, job_id: str, path: Path) -> None:
        with self._lock:
            self._active[path.resolve()] = job_id

    def unregister(self, path: Path) -> None:
        with self._lock:
            self._active.pop(path.resolve(), None)

    def is_active(self, path: Path) -> bool:
        resolved = path.resolve()
        with self._lock:
            for active in self._active:
                if resolved == active or active in resolved.parents:
                    return True
        return False

    def active_paths(self) -> set[Path]:
        with self._lock:
            return set(self._active)

    def active_job_ids(self) -> set[str]:
        with self._lock:
            return set(self._active.values())

    def __len__(self) -> int:
        with self._lock:
            return len(self._active)


@dataclass
class StorageDecision:
    allowed: bool
    reason: str = ""
    busy: bool = False  # True when waiting for other downloads to finish could help


class StorageManager:
    def __init__(
        self,
        download_dir: Path,
        max_storage_bytes: int,
        min_free_disk_bytes: int,
        stale_seconds: float,
        registry: ActiveRegistry | None = None,
    ) -> None:
        self.download_dir = download_dir
        self.max_storage_bytes = max_storage_bytes
        self.min_free_disk_bytes = min_free_disk_bytes
        self.stale_seconds = stale_seconds
        self.registry = registry or ActiveRegistry()
        self._lock = threading.Lock()
        self.reserved: dict[Path, int] = {}

    # ------------------------------------------------------------- measuring
    def usage_bytes(self) -> int:
        return directory_size(self.download_dir)

    def reserved_bytes(self) -> int:
        with self._lock:
            return sum(self.reserved.values())

    def reserve(self, job_dir: Path, amount: int) -> None:
        with self._lock:
            self.reserved[job_dir.resolve()] = max(amount, 0)

    def release(self, job_dir: Path) -> None:
        with self._lock:
            self.reserved.pop(job_dir.resolve(), None)

    # -------------------------------------------------------------- checking
    def check_before_download(self, estimated_bytes: int | None, fallback_bytes: int) -> StorageDecision:
        """Decide whether a new download may start.

        ``estimated_bytes`` is the expected final size (if known). Downloads and
        merging can temporarily need about twice the final size, so the estimate
        is doubled. Unknown sizes fall back to ``fallback_bytes``.
        """
        needed = int(estimated_bytes * 2) if estimated_bytes else int(fallback_bytes)
        needed = max(needed, 1 * MB)

        if needed > self.max_storage_bytes:
            return StorageDecision(
                False,
                f"This download needs about {needed // MB} MB of temporary space, more than the "
                f"{self.max_storage_bytes // MB} MB storage limit configured for the bot. "
                "Please choose a lower quality.",
            )

        usage = self.usage_bytes()
        if usage + needed > self.max_storage_bytes:
            busy = len(self.registry) > 0 or usage > 0
            return StorageDecision(
                False,
                "The bot's temporary storage is currently full"
                + (" because other downloads are running" if busy else "")
                + ". Please try again in a few minutes or choose a lower quality.",
                busy=busy,
            )

        free = free_disk_bytes(self.download_dir)
        if free - needed < self.min_free_disk_bytes:
            return StorageDecision(
                False,
                "The server is low on disk space right now. Please try again later.",
                busy=len(self.registry) > 0,
            )
        return StorageDecision(True)

    def job_budget_bytes(self, job_dir: Path) -> int:
        """Maximum bytes one job folder may occupy while downloading."""
        others = self.usage_bytes() - directory_size(job_dir)
        by_cap = self.max_storage_bytes - max(others, 0)
        by_disk = free_disk_bytes(self.download_dir) + directory_size(job_dir) - self.min_free_disk_bytes
        return max(min(by_cap, by_disk), 0)

    # -------------------------------------------------------------- cleaning
    def cleanup_stale(self, now: float | None = None) -> int:
        """Remove entries older than ``stale_seconds`` unless they belong to an active job."""
        if not self.download_dir.exists():
            return 0
        now = time.time() if now is None else now
        removed = 0
        for child in list(self.download_dir.iterdir()):
            if self.registry.is_active(child):
                continue
            try:
                age = now - child.stat().st_mtime
            except OSError:
                continue
            if age < self.stale_seconds:
                continue
            remove_path(child)
            removed += 1
        if removed:
            logger.info("Cleanup removed %d stale temporary item(s).", removed)
        return removed

    def cleanup_all_inactive(self) -> int:
        """Remove every temporary item that is not active (used at startup and shutdown)."""
        if not self.download_dir.exists():
            return 0
        removed = 0
        for child in list(self.download_dir.iterdir()):
            if self.registry.is_active(child):
                continue
            remove_path(child)
            removed += 1
        if removed:
            logger.info("Cleanup removed %d leftover temporary item(s).", removed)
        return removed

    def enforce_cap(self) -> int:
        """If usage exceeds the cap, delete inactive items, oldest first."""
        if self.usage_bytes() <= self.max_storage_bytes or not self.download_dir.exists():
            return 0
        removed = 0
        children = []
        for child in self.download_dir.iterdir():
            if self.registry.is_active(child):
                continue
            try:
                children.append((child.stat().st_mtime, child))
            except OSError:
                continue
        for _mtime, child in sorted(children):
            if self.usage_bytes() <= self.max_storage_bytes:
                break
            remove_path(child)
            removed += 1
        if removed:
            logger.info("Storage cap exceeded: removed %d inactive item(s).", removed)
        return removed

    def run_maintenance(self) -> int:
        return self.cleanup_stale() + self.enforce_cap()
