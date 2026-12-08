"""Best-effort mtime expiry for shared pipeline caches."""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path

_DONE: set[str] = set()
_LOCK = threading.Lock()


def ttl_seconds(env_var: str, default_days: float) -> float:
    """Return a cache TTL from a day-count environment variable; zero disables pruning."""
    raw = str(os.environ.get(env_var, "") or "").strip()
    try:
        days = float(raw) if raw else float(default_days)
    except (TypeError, ValueError):
        days = float(default_days)
    return days * 86400.0


def prune_expired_once(root: Path, *, ttl: float, label: str) -> int:
    """Remove old regular files under ``root`` once per process without following symlinks."""
    key = str(root)
    with _LOCK:
        if key in _DONE:
            return 0
        _DONE.add(key)

    if ttl <= 0:
        return 0

    try:
        if root.is_symlink() or not root.is_dir():
            return 0
    except OSError:
        return 0

    cutoff = time.time() - ttl
    removed = 0
    pending = [root]
    while pending:
        current = pending.pop()
        try:
            entries = list(os.scandir(current))
        except OSError:
            continue
        for entry in entries:
            try:
                if entry.is_symlink():
                    continue
                if entry.is_dir(follow_symlinks=False):
                    pending.append(Path(entry.path))
                    continue
                if not entry.is_file(follow_symlinks=False):
                    continue
                if entry.stat(follow_symlinks=False).st_mtime < cutoff:
                    Path(entry.path).unlink()
                    removed += 1
            except OSError:
                # Cache cleanup is hygiene only; concurrent writers/readers may win a race.
                continue

    if removed:
        print(f"{label} pruned: {removed} expired entries", flush=True)
    return removed


def _reset_for_tests() -> None:
    with _LOCK:
        _DONE.clear()


__all__ = ["prune_expired_once", "ttl_seconds"]
