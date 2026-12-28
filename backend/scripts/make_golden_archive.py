"""Write a golden organization archive for the current release (R17-11).

Usage (from ``backend/``)::

    .venv/bin/python scripts/make_golden_archive.py v1.7.0

The archive holds one generated row per exported table, encrypted with the TEST-ONLY
passphrase in ``tests/portability_golden.py``. See ``tests/fixtures/archives/README.md``.
"""

from __future__ import annotations

import asyncio
import sys
import tempfile
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))


async def _build(name: str) -> Path:
    from sqlalchemy import event
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

    from tests.conftest import _configure_sqlite_connection, build_sqlite_template
    from tests.portability_golden import GOLDEN_DIR, build_golden

    with tempfile.TemporaryDirectory() as tmp:
        template = build_sqlite_template(Path(tmp) / "golden.db")
        engine = create_async_engine(f"sqlite+aiosqlite:///{template}")
        event.listen(engine.sync_engine, "connect", _configure_sqlite_connection)
        try:
            factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
            async with factory() as session:
                data = await build_golden(session)
        finally:
            await engine.dispose()
    GOLDEN_DIR.mkdir(parents=True, exist_ok=True)
    target = GOLDEN_DIR / f"{name}.rxa"
    target.write_bytes(data)
    return target


def main(argv: list[str]) -> int:
    if len(argv) != 2 or not argv[1].replace(".", "").replace("-", "").replace("_", "").isalnum():
        print("usage: make_golden_archive.py <release-name>", file=sys.stderr)
        return 2
    path = asyncio.run(_build(argv[1]))
    print(f"wrote {path} ({path.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
