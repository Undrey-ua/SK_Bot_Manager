"""Форматування відповідей Telegram для залишків."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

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
    title = item.article_display
    lines = [
        f"📦 <b>{title}</b> — {item.product_name[:200]}",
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


def format_stock_reserve_material(article: str, product_name: str) -> str:
    """Артикул і повне найменування для тексту резерву."""
    article = (article or "").strip()
    name = (product_name or "").strip()
    if article and name:
        return f"{article} — {name}"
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