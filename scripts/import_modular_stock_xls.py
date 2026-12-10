"""Імпорт залишків з XLS у БД (CLI для Railway / локально)."""
from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from config.settings import get_settings
from bot.services.modular_stock import ModularStockService
from database.session import create_engine, create_session_factory


async def main(path: Path) -> None:
    settings = get_settings()
    engine = create_engine(settings.database_url)
    session_factory = create_session_factory(engine)
    data = path.read_bytes()
    async with session_factory() as session:
        service = ModularStockService(session)
        count, updated = await service.import_from_xls(data, updated_by_id=None)
        await session.commit()
    print(f"Imported {count} items, updated_at={updated}")
    await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "xls_path",
        type=Path,
        nargs="?",
        default=Path("Залишки модульних покриттів.xls"),
    )
    args = parser.parse_args()
    asyncio.run(main(args.xls_path))