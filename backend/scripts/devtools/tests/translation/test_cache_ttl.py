"""mtime-based expiry for shared pipeline caches."""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from services.pipeline_shared import cache_ttl


def _write(path: Path, *, age_days: float) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{}", encoding="utf-8")
    stamp = time.time() - age_days * 86400
    os.utime(path, (stamp, stamp))
    return path


def test_old_files_are_removed_but_recent_files_and_symlinks_are_kept(tmp_path: Path) -> None:
    cache_ttl._reset_for_tests()
    root = tmp_path / "_domain_context_cache"
    old = _write(root / "ab" / "old.json", age_days=100)
    fresh = _write(root / "cd" / "fresh.json", age_days=1)
    outside = _write(tmp_path / "outside.json", age_days=500)
    link = root / "outside-link.json"
    try:
        link.symlink_to(outside)
    except OSError:
        link = None

    assert cache_ttl.prune_expired_once(root, ttl=90 * 86400, label="test cache") == 1
    assert not old.exists()
    assert fresh.exists()
    assert outside.exists()
    if link is not None:
        assert link.is_symlink()


def test_pruning_is_once_per_directory_and_zero_disables_it(tmp_path: Path) -> None:
    cache_ttl._reset_for_tests()
    root = tmp_path / "cache"
    old = _write(root / "old.json", age_days=100)

    assert cache_ttl.prune_expired_once(root, ttl=0, label="off") == 0
    assert old.exists()
    assert cache_ttl.prune_expired_once(root, ttl=86400, label="again") == 0
    assert old.exists()


def test_ttl_environment_value_uses_days_and_invalid_values_fall_back(monkeypatch) -> None:
    env_name = "RETAIN_TEST_CACHE_TTL_DAYS"
    monkeypatch.delenv(env_name, raising=False)
    assert cache_ttl.ttl_seconds(env_name, 90) == 90 * 86400
    monkeypatch.setenv(env_name, "0")
    assert cache_ttl.ttl_seconds(env_name, 90) == 0
    monkeypatch.setenv(env_name, "soon")
    assert cache_ttl.ttl_seconds(env_name, 365) == 365 * 86400
