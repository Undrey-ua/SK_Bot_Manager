"""Форматування відповідей Telegram для залишків."""

from __future__ import annotations

import re
from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from bot.services.modular_stock_article import (
    extract_article_from_product_line,
    normalize_article,
)
from database.models import ModularStockItem

KYIV = ZoneInfo("Europe/Kyiv")


def format_pcs(value: Decimal) -> str:
    quantized = value
    if quantized == quantized.to_integral_value():
        return str(int(quantized))
    text = format(quantized.normalize(), "f")
    return text.replace(".", ",")


def format_sqm(value: Decimal) -> str:
    return f"{value:.2f}".replace(".", ",")


def format_stock_block(item: ModularStockItem) -> str:
    free_pcs = item.stock_pcs - item.reserve_pcs
    free_sqm = item.stock_sqm - item.reserve_sqm
    title = stock_line_title(item.article_display, item.product_name)
    lines = [
        f"📦 <b>{title[:200]}</b>",
        "",
        "<b>Залишок:</b>",
        f"• {format_pcs(item.stock_pcs)} шт.",
        f"• {format_sqm(item.stock_sqm)} м²",
        "",
        "<b>Резерв:</b>",
        f"• {format_pcs(item.reserve_pcs)} шт.",
        f"• {format_sqm(item.reserve_sqm)} м²",
        "",
        "<b>🟢 Вільно:</b>",
        f"• {format_pcs(free_pcs)} шт.",
        f"• {format_sqm(free_sqm)} м²",
    ]
    return "\n".join(lines)


_SIZE_SUFFIX_RE = re.compile(r"\s+\d+\s*[xх×]\s*\d+.*$", re.IGNORECASE)
_PACK_SUFFIX_RE = re.compile(
    r"\s*\([^)]*(?:мм|кл|шт\.?|м2|м²)[^)]*\)\s*$",
    re.IGNORECASE,
)


def _strip_leading_article(name: str, article: str) -> str:
    key = normalize_article(article) if article else ""
    if not name or not key:
        return name
    padded = name if name.endswith(" ") else f"{name} "
    found = extract_article_from_product_line(padded)
    if found != key:
        return name
    match = re.match(
        r"^(\d+(?:\s*-\s*\d+)?(?:\s+(?:LVT|SPC))?(?:\s+HB)?)\s+",
        padded,
        re.IGNORECASE,
    )
    if match is None:
        match = re.match(r"^(\d+)\s+", name)
    if match is None or match.end() > len(name):
        return name
    return name[match.end() :].strip()


def _strip_technical_suffix(name: str) -> str:
    cleaned = _SIZE_SUFFIX_RE.sub("", name).strip(" ,;—-")
    cleaned = _PACK_SUFFIX_RE.sub("", cleaned).strip(" ,;—-")
    return cleaned


def stock_line_title(article: str, product_name: str) -> str:
    """Артикул один раз і назва без повтору артикула на початку."""
    article = (article or "").strip()
    name = _strip_leading_article((product_name or "").strip(), article)
    if article and name:
        return f"{article} — {name}"
    return article or name


def format_stock_reserve_material(article: str, product_name: str) -> str:
    """Артикул і торгова назва без розміру, упаковки та повтору артикула."""
    article = (article or "").strip()
    name = _strip_technical_suffix(_strip_leading_article((product_name or "").strip(), article))
    if article and name:
        return f"{article} {name}"
    return article or name


def format_not_found(display_article: str) -> str:
    return f"❌ <b>{display_article}</b> — артикул не знайдено."


def format_updated_footer(updated_at: datetime | None) -> str:
    if updated_at is None:
        return "\n\n<i>Дані ще не завантажено. Зверніться до керівника.</i>"
    local = updated_at.astimezone(KYIV)
    return (
        f"\n\n<i>Оновлено: {local.strftime('%d.%m.%Y %H:%M')} (Київ)</i>"
    )