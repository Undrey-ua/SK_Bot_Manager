"""Парсинг Excel «Залишки модульних покриттів» (.xls)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from io import BytesIO
from typing import BinaryIO

import xlrd

from bot.services.modular_stock_article import (
    article_display,
    extract_article_from_product_line,
    is_dimension_detail_line,
)

# Очікувані підписи в шапці звіту (рядок із «Кол ост»)
_REQUIRED_HEADER_MARKERS = ("кол ост", "пло ост")


@dataclass(frozen=True)
class ParsedStockRow:
    article_normalized: str
    article_display: str
    product_name: str
    stock_pcs: Decimal
    stock_sqm: Decimal
    reserve_pcs: Decimal
    reserve_sqm: Decimal


class ModularStockParseError(Exception):
    """Некоректний файл залишків."""


def normalize_decimal_cell(value: object) -> Decimal:
    if value is None or value == "":
        return Decimal(0)
    if isinstance(value, (int, float)):
        return Decimal(str(value))
    text = str(value).strip().replace(" ", "").replace(",", ".")
    if not text:
        return Decimal(0)
    try:
        return Decimal(text)
    except InvalidOperation as exc:
        raise ModularStockParseError(f"Некоректне число: {value!r}") from exc


def _find_header_row(sheet: xlrd.sheet.Sheet) -> int | None:
    for row_idx in range(min(15, sheet.nrows)):
        col0 = str(sheet.cell_value(row_idx, 0)).casefold()
        if "кол ост" in col0 or "наименование" in col0 or "наіменування" in col0:
            return row_idx
        joined = " ".join(
            str(sheet.cell_value(row_idx, col)).casefold()
            for col in range(sheet.ncols)
        )
        if all(m in joined for m in _REQUIRED_HEADER_MARKERS):
            return row_idx
    return None


def _col_indices(header_row: list[object]) -> dict[str, int]:
    mapping: dict[str, int] = {}
    for idx, raw in enumerate(header_row):
        label = str(raw or "").casefold().replace(" ", "")
        if "колост" in label:
            mapping["stock_pcs"] = idx
        elif "плоост" in label:
            mapping["stock_sqm"] = idx
        elif "колрез" in label:
            mapping["reserve_pcs"] = idx
        elif "плорез" in label:
            mapping["reserve_sqm"] = idx
    missing = [k for k in ("stock_pcs", "stock_sqm", "reserve_pcs", "reserve_sqm") if k not in mapping]
    if missing:
        raise ModularStockParseError(
            "У файлі не знайдено колонок: " + ", ".join(missing)
        )
    return mapping


def parse_modular_stock_xls(source: bytes | BinaryIO) -> list[ParsedStockRow]:
    if isinstance(source, bytes):
        stream = BytesIO(source)
    else:
        stream = source
    try:
        book = xlrd.open_workbook(file_contents=stream.read())
    except xlrd.XLRDError as exc:
        raise ModularStockParseError("Не вдалося відкрити XLS-файл") from exc

    if not book.sheet_names():
        raise ModularStockParseError("Файл не містить аркушів")

    sheet = book.sheet_by_index(0)
    header_idx = _find_header_row(sheet)
    if header_idx is None:
        raise ModularStockParseError("Не знайдено рядок заголовків (Кол ост / Пло ост)")

    header = [sheet.cell_value(header_idx, c) for c in range(sheet.ncols)]
    cols = _col_indices(header)

    rows: list[ParsedStockRow] = []

    for row_idx in range(header_idx + 1, sheet.nrows):
        raw_name = str(sheet.cell_value(row_idx, 0) or "").strip()
        if not raw_name or raw_name.casefold() == "размер":
            continue
        if is_dimension_detail_line(raw_name):
            continue
        article_norm = extract_article_from_product_line(raw_name)
        if article_norm is None:
            continue

        stock_pcs = normalize_decimal_cell(sheet.cell_value(row_idx, cols["stock_pcs"]))
        stock_sqm = normalize_decimal_cell(sheet.cell_value(row_idx, cols["stock_sqm"]))
        reserve_pcs = normalize_decimal_cell(sheet.cell_value(row_idx, cols["reserve_pcs"]))
        reserve_sqm = normalize_decimal_cell(sheet.cell_value(row_idx, cols["reserve_sqm"]))

        rows.append(
            ParsedStockRow(
                article_normalized=article_norm,
                article_display=article_display(article_norm),
                product_name=raw_name,
                stock_pcs=stock_pcs,
                stock_sqm=stock_sqm,
                reserve_pcs=reserve_pcs,
                reserve_sqm=reserve_sqm,
            )
        )

    if not rows:
        raise ModularStockParseError("У файлі не знайдено жодного товарного рядка")

    return rows