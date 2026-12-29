"""Підписи колекцій і артикулів та зіставлення з текстом резерву."""

from __future__ import annotations

import re

_CODE_TOKEN_RE = re.compile(
    r"(\d+(?:\s*-\s*\d+)?(?:\s+(?:LVT|SPC))?(?:\s+HB)?)",
    re.IGNORECASE,
)


def normalize_article_code(text: str) -> str:
    collapsed = " ".join((text or "").strip().split()).upper()
    return re.sub(r"\s*-\s*", "-", collapsed)


def clean_article_code(code: str) -> str:
    return " ".join((code or "").strip().split())


def article_label(code: str) -> str:
    return clean_article_code(code)


def collection_label(name: str) -> str:
    return " ".join((name or "").strip().split())


def reserve_material_label(collection_name: str, article_code: str) -> str:
    collection = collection_label(collection_name)
    article = article_label(article_code)
    if collection and article:
        return f"{collection} · {article}"
    return article or collection


def sale_article_label(article_code: str | None, brand_name: str | None = None) -> str:
    if article_code:
        return article_label(article_code)
    return "—"


def extract_article_candidates(text: str) -> list[str]:
    raw = (text or "").strip()
    if not raw:
        return []
    found: list[str] = []
    seen: set[str] = set()
    for match in _CODE_TOKEN_RE.finditer(raw):
        key = normalize_article_code(match.group(1))
        if key and key not in seen:
            seen.add(key)
            found.append(key)
    whole = normalize_article_code(raw.split("·")[-1] if "·" in raw else raw.split()[0])
    if whole and whole not in seen:
        found.insert(0, whole)
    return found


def article_lookup_keys(code: str) -> set[str]:
    """Повний код і однозначні короткі частини на кшталт 4040 з 3160-4040."""
    normalized = normalize_article_code(code)
    if not normalized:
        return set()
    keys = {
        normalized,
        normalized.replace(" ", ""),
        normalized.replace("-", " "),
        normalized.replace(" ", "").replace("-", ""),
    }
    parts = [part for part in re.split(r"[\s\-]+", normalized) if part]
    if parts:
        keys.add(parts[0])
        keys.add(parts[-1])
    return {key for key in keys if key}


def candidate_matches_article(candidate: str, code: str) -> bool:
    needle = normalize_article_code(candidate)
    if not needle:
        return False
    keys = article_lookup_keys(code)
    return needle in keys or needle.replace(" ", "") in keys
