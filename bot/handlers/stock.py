from __future__ import annotations

import logging

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot.keyboards.inline import main_menu_keyboard
from bot.keyboards.reserves import reserves_regions_keyboard
from bot.keyboards.stock import (
    stock_after_lookup_keyboard,
    stock_hub_keyboard,
    stock_reserve_pick_keyboard,
)
from bot.services.modular_stock import ModularStockService
from bot.services.modular_stock_excel import ModularStockParseError
from bot.services.modular_stock_format import (
    format_stock_reserve_material,
    format_updated_footer,
)
from bot.services.region import RegionService
from bot.states.reserve import ReserveStates
from bot.states.stock import StockStates
from bot.utils.formatting import html_text
from bot.utils.messages import edit_or_replace_text
from bot.utils.roles import can_upload_modular_stock, effective_manager_id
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


def _reserve_items_from_lookup(result) -> list[dict[str, str]]:
    items: list[dict[str, str]] = []
    for item in result.found:
        article = (item.article_display or "").strip()
        name = (item.product_name or "").strip()
        if not article and not name:
            continue
        items.append({"article": article, "name": name})
    return items


async def _begin_stock_reserve(
    callback: CallbackQuery,
    state: FSMContext,
    db_user: User,
    region_service: RegionService,
    *,
    material: str,
    edit_message: bool,
) -> None:
    if callback.message is None:
        return
    regions = await region_service.list_by_manager(effective_manager_id(db_user))
    if not regions:
        text = "📦 <b>Додати резерв</b>\n\nСпочатку додайте область: 👤 Клієнти → 🗺 Мої області"
        markup = main_menu_keyboard(db_user)
        if edit_message:
            await edit_or_replace_text(callback.message, text, reply_markup=markup)
        else:
            await callback.message.answer(text, reply_markup=markup)
        await state.clear()
        return
    await state.clear()
    await state.update_data(material=material, from_stock=True)
    await state.set_state(ReserveStates.select_region)
    text = (
        "📦 <b>Додати резерв</b>\n\n"
        f"Матеріал: {html_text(material)}\n\n"
        "Оберіть область:"
    )
    markup = reserves_regions_keyboard(regions)
    if edit_message:
        await edit_or_replace_text(callback.message, text, reply_markup=markup)
    else:
        await callback.message.answer(text, reply_markup=markup)


@router.message(StockStates.query, F.text)
async def stock_query_text(
    message: Message,
    state: FSMContext,
    modular_stock_service: ModularStockService,
) -> None:
    lines = [ln for ln in (message.text or "").splitlines() if ln.strip()]
    result = await modular_stock_service.lookup_articles(lines)
    reserve_items = _reserve_items_from_lookup(result)
    await state.update_data(stock_reserve_items=reserve_items)
    body = modular_stock_service.format_lookup_response(result)
    chunks = _split_telegram_text(body)
    for index, chunk in enumerate(chunks):
        is_last = index == len(chunks) - 1
        await message.answer(
            chunk,
            reply_markup=stock_after_lookup_keyboard(can_reserve=bool(reserve_items))
            if is_last
            else None,
        )


@router.callback_query(F.data == "stock:reserve")
async def stock_reserve_start(
    callback: CallbackQuery,
    state: FSMContext,
    db_user: User,
    region_service: RegionService,
) -> None:
    data = await state.get_data()
    items = data.get("stock_reserve_items") or []
    if not isinstance(items, list) or not items:
        await callback.answer("Немає позиції для резерву. Зробіть пошук ще раз.", show_alert=True)
        return
    await callback.answer()
    if callback.message is None:
        return
    if len(items) == 1:
        item = items[0]
        material = format_stock_reserve_material(
            str(item.get("article") or ""),
            str(item.get("name") or ""),
        )
        await _begin_stock_reserve(
            callback,
            state,
            db_user,
            region_service,
            material=material,
            edit_message=False,
        )
        return
    await callback.message.answer(
        "📦 <b>Резерв</b>\n\nОберіть позицію із залишків:",
        reply_markup=stock_reserve_pick_keyboard(items),
    )


@router.callback_query(F.data.regexp(r"^stock:reserve:\d+$"))
async def stock_reserve_pick(
    callback: CallbackQuery,
    state: FSMContext,
    db_user: User,
    region_service: RegionService,
) -> None:
    data = await state.get_data()
    items = data.get("stock_reserve_items") or []
    if not isinstance(items, list) or not items:
        await callback.answer("Запит застарів. Зробіть пошук ще раз.", show_alert=True)
        return
    index = int((callback.data or "").rsplit(":", 1)[-1])
    if index < 0 or index >= len(items):
        await callback.answer("Позицію не знайдено", show_alert=True)
        return
    await callback.answer()
    item = items[index]
    material = format_stock_reserve_material(
        str(item.get("article") or ""),
        str(item.get("name") or ""),
    )
    if not material:
        await callback.answer("У позиції немає назви", show_alert=True)
        return
    await _begin_stock_reserve(
        callback,
        state,
        db_user,
        region_service,
        material=material,
        edit_message=True,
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