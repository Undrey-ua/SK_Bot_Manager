"""Тести залишків модульних покриттів."""

from __future__ import annotations

import unittest
from decimal import Decimal
from pathlib import Path

from bot.services.modular_stock_format import (
    format_stock_reserve_material,
    stock_line_title,
)
from bot.services.modular_stock_article import (
    normalize_article,
    parse_user_article_line,
)
from bot.services.modular_stock_excel import parse_modular_stock_xls

ROOT = Path(__file__).resolve().parents[1]
XLS_PATH = ROOT / "Залишки модульних покриттів.xls"


class TestStockReserveMaterial(unittest.TestCase):
    def test_article_and_trade_name(self) -> None:
        self.assertEqual(
            format_stock_reserve_material("3161-4036", "Novocore Oak"),
            "3161-4036 Novocore Oak",
        )

    def test_drops_duplicate_article_and_size(self) -> None:
        self.assertEqual(
            format_stock_reserve_material(
                "03826",
                "03826 Acoustic Solida Traditional Oak 1219 x 178 x 5мм "
                "(0,30 мм/32 кл; 12 шт./2,61 м2)",
            ),
            "03826 Acoustic Solida Traditional Oak",
        )

    def test_stock_line_does_not_repeat_article(self) -> None:
        self.assertEqual(
            stock_line_title(
                "03826",
                "03826 Acoustic Solida Traditional Oak 1219 x 178 x 4мм",
            ),
            "03826 — Acoustic Solida Traditional Oak 1219 x 178 x 4мм",
        )

    def test_article_only(self) -> None:
        self.assertEqual(format_stock_reserve_material("22212", "  "), "22212")


class TestArticleNormalization(unittest.TestCase):
    def test_dash_spaces(self) -> None:
        self.assertEqual(normalize_article("3161 - 4036"), "3161-4036")
        self.assertEqual(normalize_article("3161-4036"), "3161-4036")

    def test_user_lines(self) -> None:
        self.assertEqual(parse_user_article_line("7587 LVT HB"), "7587 LVT HB")
        self.assertEqual(parse_user_article_line("7587 lvt"), "7587 LVT")
        self.assertEqual(parse_user_article_line("22212"), "22212")
        self.assertEqual(parse_user_article_line("3161 - 4036"), "3161-4036")


class TestExcelParsing(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if not XLS_PATH.is_file():
            raise unittest.SkipTest("Excel file not in repo root")
        cls.rows = parse_modular_stock_xls(XLS_PATH.read_bytes())
        cls.by_article = {r.article_normalized: r for r in cls.rows}

    def test_parses_rows(self) -> None:
        self.assertGreater(len(self.rows), 50)

    def test_lookup_7587_lvt(self) -> None:
        row = self.by_article.get("7587 LVT")
        self.assertIsNotNone(row)
        assert row is not None
        self.assertEqual(row.stock_pcs, Decimal("80"))
        self.assertEqual(row.reserve_pcs, Decimal("21"))

    def test_lookup_7587_lvt_hb(self) -> None:
        row = self.by_article["7587 LVT HB"]
        self.assertEqual(row.stock_pcs, Decimal("44"))

    def test_lookup_7587_spc_hb(self) -> None:
        row = self.by_article["7587 SPC HB"]
        self.assertEqual(row.stock_pcs, Decimal("71"))

    def test_7587_spc_not_merged_with_hb(self) -> None:
        self.assertNotIn("7587 SPC", self.by_article)
        self.assertNotEqual(
            self.by_article.get("7587 SPC HB") and self.by_article.get("7587 LVT HB"),
            None,
        )

    def test_3161_4036(self) -> None:
        row = self.by_article["3161-4036"]
        self.assertEqual(row.stock_pcs, Decimal("17"))

    def test_22212(self) -> None:
        row = self.by_article["22212"]
        self.assertEqual(row.stock_pcs, Decimal("106"))

    def test_exact_only_no_partial(self) -> None:
        self.assertIsNone(self.by_article.get("7587"))
        self.assertIsNone(self.by_article.get("7587 LVT H"))


class TestCrossLookup(unittest.TestCase):
    def test_distinct_variants(self) -> None:
        if not XLS_PATH.is_file():
            self.skipTest("no xls")
        rows = parse_modular_stock_xls(XLS_PATH.read_bytes())
        by = {r.article_normalized: r for r in rows}
        keys = ("7587 SPC HB", "7587 LVT", "7587 LVT HB")
        for key in keys:
            self.assertIn(key, by)
        self.assertNotIn("7587 SPC", by)
        spc_hb = by["7587 SPC HB"].stock_pcs
        lvt = by["7587 LVT"].stock_pcs
        self.assertNotEqual(spc_hb, lvt)


class TestUploadRoles(unittest.TestCase):
    def test_manager_cannot_upload(self) -> None:
        from bot.utils.roles import can_upload_modular_stock
        from database.models import User, UserRole

        mgr = User(id=1, name="M", role=UserRole.MANAGER.value, telegram_id=1)
        self.assertFalse(can_upload_modular_stock(mgr))


if __name__ == "__main__":
    unittest.main()