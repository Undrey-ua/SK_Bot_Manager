"""Нормалізація та розбір артикулів залишків."""

from __future__ import annotations

import re

_ARTICLE_PREFIX_RE = re.compile(
    r"^(\d+(?:\s*-\s*\d+)?(?:\s+(?:LVT|SPC))?(?:\s+HB)?)\s+",
    re.IGNORECASE,
)
_USER_ARTICLE_LINE_RE = re.compile(
    r"^(\d+(?:\s*-\s*\d+)?(?:\s+(?:LVT|SPC))?(?:\s+HB)?)$",
    re.IGNORECASE,
)
_DIMENSION_LINE_RE = re.compile(r"^\d+[,.]\d+\s*=")


def normalize_article(text: str) -> str:
    """Єдиний ключ пошуку: верхній регістр, пробіли, дефіс 3161-4036."""
    collapsed = " ".join(text.strip().split()).upper()
    return re.sub(r"\s*-\s*", "-", collapsed)


def article_display(article_normalized: str) -> str:
    """Відображення: дефіс з пробілами для складених артикулів."""
    m = re.fullmatch(r"(\d+)-(\d+)(.*)", article_normalized)
    if m:
        tail = m.group(3).strip()
        base = f"{m.group(1)} - {m.group(2)}"
        return f"{base} {tail}".strip() if tail else base
    return article_normalized


def is_dimension_detail_line(text: str) -> bool:
    return bool(_DIMENSION_LINE_RE.match(text.strip()))


def extract_article_from_product_line(line: str) -> str | None:
    """Артикул із повного рядка товару (колонка «Товар»)."""
    text = line.strip()
    if not text or not text[0].isdigit():
        return None
    if is_dimension_detail_line(text):
        return None
    match = _ARTICLE_PREFIX_RE.match(text)
    if match:
        return normalize_article(match.group(1))
    match_short = re.match(r"^(\d+)\s+", text)
    if match_short:
        return normalize_article(match_short.group(1))
    return None


def parse_user_article_line(line: str) -> str | None:
    """Артикул із запиту менеджера (може бути лише артикул без назви)."""
    text = line.strip()
    if not text:
        return None
    if not text[0].isdigit():
        return None
    user_match = _USER_ARTICLE_LINE_RE.match(text)
    if user_match:
        return normalize_article(user_match.group(1))
    extracted = extract_article_from_product_line(text + " ")
    if extracted:
        return extracted
    return None