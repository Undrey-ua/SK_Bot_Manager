"""Простий in-memory TTL-кеш для важких сторінок (один процес uvicorn)."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from typing import TypeVar

T = TypeVar("T")

logger = logging.getLogger("sk.perf")

_store: dict[str, tuple[float, object]] = {}
_inflight: dict[str, asyncio.Task] = {}
_guard = asyncio.Lock()
_generation = 0
DEFAULT_TTL_SECONDS = 600


def _purge_expired(now: float) -> None:
    expired = [key for key, (expires_at, _) in _store.items() if expires_at <= now]
    for key in expired:
        _store.pop(key, None)


def get_cached(key: str) -> object | None:
    now = time.monotonic()
    entry = _store.get(key)
    if entry is None:
        return None
    expires_at, value = entry
    if expires_at <= now:
        _store.pop(key, None)
        return None
    return value


def set_cached(key: str, value: object, *, ttl: int = DEFAULT_TTL_SECONDS) -> None:
    now = time.monotonic()
    if len(_store) > 256:
        _purge_expired(now)
    _store[key] = (now + ttl, value)


def _on_load_done(key: str, task: asyncio.Task) -> None:
    current = _inflight.get(key)
    if current is task:
        _inflight.pop(key, None)
    if task.cancelled():
        return
    exc = task.exception()
    if exc is not None:
        # Текст винятку може містити параметри SQL — у лог лише група ключа.
        logger.warning("cache loader failed group=%s", key.split(":", 1)[0])


async def _load(
    key: str,
    loader: Callable[[], Awaitable[T]],
    ttl: int,
    generation: int,
) -> T:
    value = await loader()
    # None не відрізнити від промаху. Невдалий loader сюди не доходить.
    if value is None or generation != _generation:
        return value
    set_cached(key, value, ttl=ttl)
    return value


async def get_or_load(
    key: str,
    loader: Callable[[], Awaitable[T]],
    *,
    ttl: int = DEFAULT_TTL_SECONDS,
) -> T:
    cached = get_cached(key)
    if cached is not None:
        return cached  # type: ignore[return-value]

    async with _guard:
        cached = get_cached(key)
        if cached is not None:
            return cached  # type: ignore[return-value]
        task = _inflight.get(key)
        if task is None:
            generation = _generation
            task = asyncio.create_task(
                _load(key, loader, ttl, generation),
                name="ttl-cache",
            )
            _inflight[key] = task
            task.add_done_callback(lambda done, cache_key=key: _on_load_done(cache_key, done))

    return await asyncio.shield(task)


def invalidate_prefix(prefix: str) -> None:
    global _generation
    _generation += 1
    for key in list(_store):
        if key.startswith(prefix):
            _store.pop(key, None)


def invalidate_sales_analytics_cache() -> None:
    """Скинути кеш блоку продажів після create/update/delete."""
    invalidate_prefix("sales-bundle:")
