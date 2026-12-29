"""Каталог колекцій і артикулів."""

from __future__ import annotations

import unittest

from database.catalog_seed import CATALOG_MERGES, CATALOG_SEED
from utils.catalog import (
    candidate_matches_article,
    extract_article_candidates,
    normalize_article_code,
    reserve_material_label,
)


class TestCatalogSeed(unittest.TestCase):
    def test_seed_has_stands_collections_and_articles(self) -> None:
        collections = {name for _stand, name, _brand, _arts in CATALOG_SEED}
        self.assertIn("Living", collections)
        self.assertIn("Carmelita", collections)
        self.assertIn("Fortica", collections)
        living = next(row for row in CATALOG_SEED if row[1] == "Living")
        self.assertEqual(living[0], "Tarkett SPC")
        self.assertIn("280064001", living[3])
        self.assertNotIn("Tarkett Living", collections)
        self.assertNotIn("Tarkett Herringbone", collections)
        self.assertEqual(
            dict(CATALOG_MERGES),
            {
                "Tarkett Living": "Tarkett: SPC Living 55",
                "Tarkett Herringbone": "Tarkett: SPC Herringbone 55",
            },
        )

    def test_article_codes_are_unique_inside_collection(self) -> None:
        for _stand, name, _brand, articles in CATALOG_SEED:
            self.assertEqual(len(articles), len(set(articles)), name)


class TestCatalogLabels(unittest.TestCase):
    def test_reserve_material_label(self) -> None:
        self.assertEqual(
            reserve_material_label("Living", "280064001"),
            "Living · 280064001",
        )

    def test_match_article_from_stock_material(self) -> None:
        candidates = extract_article_candidates("3161-4036 Novocore Oak")
        self.assertIn(normalize_article_code("3161 - 4036"), candidates)

    def test_match_article_from_reserve_label(self) -> None:
        candidates = extract_article_candidates("Pureloc40 · 3161 - 4036")
        self.assertIn(normalize_article_code("3161-4036"), candidates)

    def test_short_stock_code_matches_full_article(self) -> None:
        self.assertTrue(candidate_matches_article("4040", "3160 - 4040"))
        self.assertTrue(candidate_matches_article("2594", "2594"))
        self.assertTrue(candidate_matches_article("7590 LVT HB", "7590 LVT HB"))
        self.assertFalse(candidate_matches_article("7590 LVT", "7590 LVT HB"))
