"""Golden archive generator and reference-row helper (R17-11).

The passphrase is a TEST-ONLY value: golden archives hold generated placeholder data and must
never contain real customer data.
"""

from __future__ import annotations

from pathlib import Path
from uuid import UUID

from sqlalchemy import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import Base
from app.domains.portability.registry import Policy, exported_tables, get_entry, iter_entries
from tests.portability_generic_seed import Seeded, build_row, seed_organization
from tests.portability_roundtrip_support import Dump, attach_files, export_archive

GOLDEN_PASSPHRASE = "golden-archive-test-passphrase-not-a-secret"
GOLDEN_DIR = Path(__file__).parent / "fixtures" / "archives"
GOLDEN_ORG = UUID("00000000-0000-4000-8000-0000000017b0")
T = Base.metadata.tables


async def build_golden(session: AsyncSession) -> bytes:
    """A small archive with one generated row in every exported table."""
    seeded = await seed_organization(session, GOLDEN_ORG, tag="golden")
    await attach_files(session, seeded)
    return await export_archive(session, GOLDEN_ORG, seeded.storage, passphrase=GOLDEN_PASSPHRASE)


async def ensure_reference_rows(target: AsyncSession, dump: Dump) -> None:
    """Create the instance rows (plans, providers, ...) the archive rows point at."""
    wanted: dict[str, set[object]] = {}
    for table in exported_tables():
        for column in T[table].columns:
            for fk in column.foreign_keys:
                parent = fk.column.table.name
                if get_entry(parent).policy is Policy.REFERENCE_ONLY:
                    values = {r[column.name] for r in dump.tables[table] if r.get(column.name)}
                    wanted.setdefault(parent, set()).update(values)
    seeded = Seeded(org=GOLDEN_ORG)
    for entry in iter_entries():
        if entry.policy is not Policy.REFERENCE_ONLY:
            continue
        for number, value in enumerate(sorted(wanted.get(entry.table, ()), key=str), start=1):
            row = build_row(T[entry.table], seeded, tag="ref", counter=number, secrets=False,
                            context={})  # fmt: skip
            pk = next(c.name for c in T[entry.table].primary_key.columns)
            row[pk] = UUID(str(value))
            await target.execute(insert(T[entry.table]).values(**row))
    await target.commit()
