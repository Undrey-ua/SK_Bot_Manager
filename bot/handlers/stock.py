from __future__ import annotations

import logging

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot.keyboards.stock import stock_after_lookup_keyboard, stock_hub_keyboard
from bot.services.modular_stock import ModularStockService
from bot.services.modular_stock_excel import ModularStockParseError
from bot.services.modular_stock_format import format_updated_footer
from bot.states.stock import StockStates
from bot.utils.messages import edit_or_replace_text
from bot.utils.roles import can_upload_modular_stock
from database.models import User

logger = logging.getLogger(__name__)

router = Router(name="stock")

_MAX_MESSAGE_LEN = 4000


def _split_telegram_text(text: str, limit: int = _MAX_MESSAGE_LEN) -> list[str]:
    if len(text) <= limit:
        return [text]
    chunks: list[str] = []
    rest = text
    while rest:
        if len(rest) <= limit:
            chunks.append(rest)
            break
        cut = rest.rfind("\n\n", 0, limit)
        if cut < limit // 2:
            cut = rest.rfind("\n", 0, limit)
        if cut <= 0:
            cut = limit
        chunks.append(rest[:cut].strip())
        rest = rest[cut:].strip()
    return chunks


async def _send_stock_hub(message: Message, *, db_user: User, service: ModularStockService) -> None:
    updated = await service.get_updated_at()
    footer = format_updated_footer(updated)
    await message.answer(
        "📦 <b>Залишки</b>\n\n"
        "Надішліть один або кілька артикулів, кожен з нового рядка.\n"
        "Пошук лише за повним артикулом."
        f"{footer}",
        reply_markup=stock_hub_keyboard(can_upload=can_upload_modular_stock(db_user)),
    )


@router.callback_query(F.data == "stock:hub")
async def stock_hub(
    callback: CallbackQuery,
    state: FSMContext,
    db_user: User,
    modular_stock_service: ModularStockService,
) -> None:
    await callback.answer()
    if callback.message is None:
        return
    await state.set_state(StockStates.query)
    updated = await modular_stock_service.get_updated_at()
    footer = format_updated_footer(updated)
    await edit_or_replace_text(
        callback.message,
        "📦 <b>Залишки</b>\n\n"
        "Надішліть один або кілька артикулів, кожен з нового рядка.\n"
        "Пошук лише за повним артикулом."
        f"{footer}",
        reply_markup=stock_hub_keyboard(can_upload=can_upload_modular_stock(db_user)),
    )


@router.callback_query(F.data == "stock:upload")
async def stock_upload_prompt(
    callback: CallbackQuery,
    state: FSMContext,
    db_user: User,
) -> None:
    if not can_upload_modular_stock(db_user):
        await callback.answer("Немає доступу", show_alert=True)
        return
    await callback.answer()
    if callback.message is None:
        return
    await state.set_state(StockStates.await_upload)
    await callback.message.edit_text(
        "📤 <b>Оновлення залишків</b>\n\n"
        "Надішліть файл Excel у форматі <b>.xls</b> "
        "(«Залишки модульних покриттів»).\n\n"
        "Попередні дані зміняться лише після успішної перевірки файлу.",
        reply_markup=stock_hub_keyboard(can_upload=True),
    )


@router.message(StockStates.query, F.text)
async def stock_query_text(
    message: Message,
    modular_stock_service: ModularStockService,
) -> None:
    lines = [ln for ln in (message.text or "").splitlines() if ln.strip()]
    result = await modular_stock_service.lookup_articles(lines)
    body = modular_stock_service.format_lookup_response(result)
    chunks = _split_telegram_text(body)
    for index, chunk in enumerate(chunks):
        is_last = index == len(chunks) - 1
        await message.answer(
            chunk,
            reply_markup=stock_after_lookup_keyboard() if is_last else None,
        )


@router.message(StockStates.await_upload, F.document)
async def stock_upload_document(
    message: Message,
    state: FSMContext,
    bot: Bot,
    db_user: User,
    modular_stock_service: ModularStockService,
) -> None:
    if not can_upload_modular_stock(db_user):
        await message.answer("❌ Немає доступу до оновлення залишків.")
        return

    doc = message.document
    if doc is None:
        return
    name = (doc.file_name or "").casefold()
    if not name.endswith(".xls"):
        await message.answer(
            "❌ Потрібен файл формату <b>.xls</b>. "
            "Збережіть звіт у старому форматі Excel або надішліть оригінальний файл."
        )
        return

    try:
        file = await bot.get_file(doc.file_id)
        if file.file_path is None:
            raise ValueError("empty file path")
        buffer = await bot.download_file(file.file_path)
        data = buffer.read()
        count, updated_at = await modular_stock_service.import_from_xls(
            data,
            updated_by_id=db_user.id,
        )
    except ModularStockParseError as exc:
        logger.warning("Stock import rejected for user %s: %s", db_user.id, exc)
        await message.answer(
            f"❌ Файл не прийнято.\n\n{exc}\n\nПопередні дані залишились без змін."
        )
        return
    except Exception:
        logger.exception("Stock import failed for user %s", db_user.id)
        await message.answer(
            "❌ Не вдалося обробити файл. Попередні дані залишились без змін."
        )
        return

    await state.set_state(StockStates.query)
    local_footer = format_updated_footer(updated_at)
    await message.answer(
        f"✅ Залишки оновлено.\n"
        f"Завантажено позицій: <b>{count}</b>."
        f"{local_footer}",
        reply_markup=stock_hub_keyboard(can_upload=True),
    )


@router.message(StockStates.await_upload)
async def stock_upload_waiting(message: Message) -> None:
    await message.answer(
        "Надішліть документ Excel (<b>.xls</b>) або натисніть «Меню».",
    )