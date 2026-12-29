from __future__ import annotations

from fastapi import Request


def query_int(
    request: Request,
    name: str,
    *,
    default: int | None = None,
) -> int | None:
    """Read optional int from query string; empty string from HTML forms → default."""
    raw = request.query_params.get(name)
    if raw is None or str(raw).strip() == "":
        return default
    return int(raw)


def query_str(
    request: Request,
    name: str,
    *,
    default: str | None = None,
) -> str | None:
    raw = request.query_params.get(name)
    if raw is None or str(raw).strip() == "":
        return default
    return str(raw).strip()


def query_ints(request: Request, name: str) -> tuple[int, ...]:
    values: list[int] = []
    seen: set[int] = set()
    for raw in request.query_params.getlist(name):
        text = str(raw).strip()
        if not text or not text.isdigit():
            continue
        value = int(text)
        if value in seen:
            continue
        seen.add(value)
        values.append(value)
    return tuple(values)


def query_strs(request: Request, name: str) -> tuple[str, ...]:
    values: list[str] = []
    seen: set[str] = set()
    for raw in request.query_params.getlist(name):
        text = str(raw).strip()
        if not text or text in seen:
            continue
        seen.add(text)
        values.append(text)
    return tuple(values)
