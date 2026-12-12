"""Структурований час виконання для Railway Logs.

Формат рядка: ``perf op=<назва> duration_ms=<число>``.
Повільні операції додатково мають ``slow=1`` — за цим полем їх видно у логах.
У рядок не потрапляють паролі, токени, коментарі та тексти запитів.
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

logger = logging.getLogger("sk.perf")

SLOW_MS = 300

_LEAD_RE = re.compile(r"^\s*(select|insert|update|delete|with)\b", re.IGNORECASE)
_TABLE_RE = re.compile(
    r"\b(?:from|into|update)\s+([a-zA-Z_][a-zA-Z0-9_]*)",
    re.IGNORECASE,
)


def sql_op_name(statement: str) -> str:
    """Коротка назва SQL без літералів і параметрів."""
    text = statement or ""
    lead = _LEAD_RE.search(text)
    verb = lead.group(1).lower() if lead else "sql"
    if verb == "with":
        verb = "select"
    table_match = _TABLE_RE.search(text)
    table = table_match.group(1).lower() if table_match else "query"
    return f"sql.{verb}_{table}"


def log_perf(op: str, duration_ms: float, **fields: str | int) -> None:
    parts = [f"perf op={op}", f"duration_ms={duration_ms:.1f}"]
    if duration_ms >= SLOW_MS:
        parts.append("slow=1")
    for key, value in fields.items():
        parts.append(f"{key}={value}")
    logger.info(" ".join(parts))


@asynccontextmanager
async def perf_span(op: str) -> AsyncIterator[None]:
    started = time.perf_counter()
    try:
        yield
    finally:
        log_perf(op, (time.perf_counter() - started) * 1000)


class PerfMiddleware:
    """Загальний час HTTP-запиту. Без query string, cookie і тіла."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = scope.get("path") or ""
        if path == "/health" or path.startswith("/static"):
            await self.app(scope, receive, send)
            return
        started = time.perf_counter()
        status = 500

        async def send_wrapper(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = int(message["status"])
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            log_perf(
                "http",
                (time.perf_counter() - started) * 1000,
                method=str(scope.get("method") or ""),
                path=path,
                status=status,
            )
