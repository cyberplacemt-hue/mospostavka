"""Простой TTL-кэш в памяти для результатов HTTP-запросов."""
from __future__ import annotations

import time
from threading import Lock
from typing import Any

_cache: dict[str, tuple[float, Any]] = {}
_lock = Lock()
_ttl = 300.0


def get(key: str) -> Any | None:
    with _lock:
        entry = _cache.get(key)
        if entry is None:
            return None
        ts, value = entry
        if time.monotonic() - ts > _ttl:
            del _cache[key]
            return None
        return value


def set(key: str, value: Any, ttl: float = 300.0) -> None:
    global _ttl
    _ttl = ttl
    with _lock:
        _cache[key] = (time.monotonic(), value)


def clear() -> None:
    with _lock:
        _cache.clear()
