from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from bot.services.modular_stock_format import stock_line_title


def stock_hub_keyboard(*, can_upload: bool) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    if can_upload:
        builder.row(
            InlineKeyboardButton(
                text="📤 Завантажити Excel",
                callback_data="stock:upload",
            )
        )
    builder.row(InlineKeyboardButton(text="◀️ Меню", callback_data="menu:main"))
    return builder.as_markup()


def stock_after_lookup_keyboard(*, can_reserve: bool = False) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    if can_reserve:
        builder.row(
            InlineKeyboardButton(text="+Резерв", callback_data="stock:reserve"),
        )
    builder.row(
        InlineKeyboardButton(text="Ще залишки", callback_data="stock:hub"),
        InlineKeyboardButton(text="🏠 Головне меню", callback_data="menu:main"),
    )
    return builder.as_markup()


def stock_reserve_pick_keyboard(items: list[dict[str, str]]) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for index, item in enumerate(items[:30]):
        label = stock_line_title(
            str(item.get("article") or ""),
            str(item.get("name") or ""),
        )
        builder.row(
            InlineKeyboardButton(
                text=label[:60] or f"Позиція {index + 1}",
                callback_data=f"stock:reserve:{index}",
            )
        )
    builder.row(InlineKeyboardButton(text="◀️ Назад", callback_data="stock:hub"))
    return builder.as_markup()