from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder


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


def stock_after_lookup_keyboard() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text="Ще залишки", callback_data="stock:hub"),
        InlineKeyboardButton(text="🏠 Головне меню", callback_data="menu:main"),
    )
    return builder.as_markup()