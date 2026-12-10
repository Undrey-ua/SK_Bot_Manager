"""Сервіс залишків модульних покриттів."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from bot.services.modular_stock_article import (
    article_display,
    parse_user_article_line,
)
from bot.services.modular_stock_excel import (
    ModularStockParseError,
    ParsedStockRow,
    parse_modular_stock_xls,
)
from bot.services.modular_stock_format import (
    format_not_found,
    format_stock_block,
    format_updated_footer,
)
from database.models import ModularStockItem
from database.repositories.modular_stock import ModularStockRepository

logger = logging.getLogger(__name__)


@dataclass
class StockQueryResult:
    found: list[ModularStockItem]
    not_found_display: list[str]
    updated_at: object


class ModularStockService:
    def __init__(self, session: AsyncSession) -> None:
        self._repo = ModularStockRepository(session)

    async def get_updated_at(self):
        meta = await self._repo.get_meta()
        return meta.updated_at

    async def has_data(self) -> bool:
        return await self._repo.count_items() > 0

    async def lookup_articles(self, lines: list[str]) -> StockQueryResult:
        ordered_keys: list[str] = []
        display_by_key: dict[str, str] = {}
        for line in lines:
            key = parse_user_article_line(line)
            if key is None:
                continue
            if key not in display_by_key:
                ordered_keys.append(key)
                display_by_key[key] = article_display(key)

        found_map = await self._repo.find_by_articles(ordered_keys)
        found: list[ModularStockItem] = []
        not_found: list[str] = []
        for key in ordered_keys:
            items = found_map.get(key) or []
            if items:
                found.extend(items)
            else:
                not_found.append(display_by_key[key])

        meta = await self._repo.get_meta()
        return StockQueryResult(
            found=found,
            not_found_display=not_found,
            updated_at=meta.updated_at,
        )

    def format_lookup_response(self, result: StockQueryResult) -> str:
        parts: list[str] = []
        for item in result.found:
            parts.append(format_stock_block(item))
        for label in result.not_found_display:
            parts.append(format_not_found(label))
        if not parts:
            return (
                "Надішліть один або кілька артикулів, кожен з нового рядка."
                + format_updated_footer(result.updated_at)
            )
        body = "\n\n".join(parts)
        return body + format_updated_footer(result.updated_at)

    async def import_from_xls(
        self,
        data: bytes,
        *,
        updated_by_id: int | None,
    ) -> tuple[int, object]:
        parsed = await asyncio.to_thread(_parse_safe, data)
        items = [_to_model(row) for row in parsed]
        updated_at = await self._repo.replace_all(items, updated_by_id=updated_by_id)
        logger.info(
            "Modular stock imported: %s rows by user_id=%s",
            len(items),
            updated_by_id,
        )
        return len(items), updated_at


def _parse_safe(data: bytes) -> list[ParsedStockRow]:
    try:
        return parse_modular_stock_xls(data)
    except ModularStockParseError:
        raise
    except Exception as exc:
        logger.exception("Unexpected error parsing stock XLS")
        raise ModularStockParseError("Помилка читання файлу") from exc


def _to_model(row: ParsedStockRow) -> ModularStockItem:
    return ModularStockItem(
        article_normalized=row.article_normalized,
        article_display=row.article_display,
        product_name=row.product_name,
        stock_pcs=row.stock_pcs,
        stock_sqm=row.stock_sqm,
        reserve_pcs=row.reserve_pcs,
        reserve_sqm=row.reserve_sqm,
    )