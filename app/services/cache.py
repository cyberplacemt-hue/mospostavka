"""Простой TTL-кэш в памяти для результатов HTTP-запросов."""
from __future__ import annotations

import time
from threading import Lock
from typing import Any

_cache: dict[str, tuple[float, Any, float]] = {}
_lock = Lock()
_MAX_ENTRIES = 500


def get(key: str) -> Any | None:
    with _lock:
        entry = _cache.get(key)
        if entry is None:
            return None
        ts, value, ttl = entry
        if time.monotonic() - ts > ttl:
            del _cache[key]
            return None
        return value


def set(key: str, value: Any, ttl: float = 300.0) -> None:
    with _lock:
        if len(_cache) >= _MAX_ENTRIES:
            _evict_locked()
        _cache[key] = (time.monotonic(), value, ttl)


def clear() -> None:
    with _lock:
        _cache.clear()


def _evict_locked() -> None:
    now = time.monotonic()
    expired = [k for k, (ts, _, ttl) in _cache.items() if now - ts > ttl]
    for k in expired:
        del _cache[k]
    if len(_cache) >= _MAX_ENTRIES:
        oldest = min(_cache, key=lambda k: _cache[k][0])
        del _cache[oldest]
