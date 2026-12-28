"""Stored-file edge cases of the export (R17-05): unsafe keys, URLs, failures, checksums."""

from __future__ import annotations

import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.portability.services.export import objects
from app.domains.portability.services.export.findings import StrictExportError
from app.domains.portability.services.export.options import ExportOptions
from app.models.document import Document
from app.models.user import User
from tests.portability_export_support import FakeS3, World, make_deps, seed_world
from tests.test_portability_export_e2e import export, open_archive


@pytest.fixture
async def world(db_session: AsyncSession) -> World:
    return await seed_world(db_session)


async def set_key(session: AsyncSession, document_id: object, key: str) -> None:
    await session.execute(
        update(Document).where(Document.id == document_id).values(storage_object_key=key)
    )
    await session.commit()


async def refs_of(data: bytes) -> dict[str, dict[str, object]]:
    reader = open_archive(data)
    return {r["row_id"]: r for r in reader.iter_table_rows(objects.REFS_TABLE)}


@pytest.mark.parametrize(
    "key",
    ["../etc/passwd", "/abs/key", "a\\b", "a/../b"],
)
async def test_unsafe_keys_are_refused(db_session: AsyncSession, world: World, key: str) -> None:
    await set_key(db_session, world.doc_a1, key)
    storage = FakeS3({**world.storage, key: b"should never be read"})
    data, _ = await export(world.org_a, make_deps(db_session, storage))
    row = (await refs_of(data))[str(world.doc_a1)]
    assert row["status"] == "unsafe_key" and row["sha256"] is None
    warnings = open_archive(data).report.warnings
    assert any("reference was refused" in w for w in warnings)
    assert not any(key in w for w in warnings)


async def test_keys_outside_the_exporting_orgs_prefixes_are_refused(
    db_session: AsyncSession, world: World
) -> None:
    """A forged row must not make the export read another tenant's (or another user's) file."""
    forged = [
        (world.doc_a1, f"uploads/{world.org_b}/{world.user_b}/other.pdf"),
        (world.doc_a2, f"connectors/{world.org_b}/x.pdf"),
        (world.doc_a_missing, "avatars/someone/face.png"),
    ]
    for doc, key in forged:
        await set_key(db_session, doc, key)
    storage = FakeS3({**world.storage, **{key: b"other tenant" for _, key in forged}})
    data, _ = await export(world.org_a, make_deps(db_session, storage))
    refs = await refs_of(data)
    assert [refs[str(doc)]["status"] for doc, _ in forged] == ["unsafe_key"] * 3


async def test_avatar_keys_must_sit_under_the_users_own_prefix(
    db_session: AsyncSession, world: World
) -> None:
    other = f"avatars/{world.user_b}/face.png"
    await db_session.execute(
        update(User).where(User.id == world.user_shared).values(avatar_url=other)
    )
    await db_session.commit()
    storage = FakeS3({**world.storage, other: b"not yours"})
    data, _ = await export(world.org_a, make_deps(db_session, storage))
    assert (await refs_of(data))[str(world.user_shared)]["status"] == "unsafe_key"


@pytest.mark.parametrize("base", ["uploads", "connectors", "sample"])
async def test_every_real_document_prefix_is_accepted(
    db_session: AsyncSession, world: World, base: str
) -> None:
    key = f"{base}/{world.org_a}/file.pdf"
    await set_key(db_session, world.doc_a1, key)
    data, _ = await export(world.org_a, make_deps(db_session, FakeS3({key: b"ok"})))
    assert (await refs_of(data))[str(world.doc_a1)]["status"] == "stored"


async def test_portability_prefix_keys_are_refused(db_session: AsyncSession, world: World) -> None:
    key = f"portability/{world.org_a}/{world.doc_a1}/archive.rxa"
    await set_key(db_session, world.doc_a1, key)
    data, _ = await export(world.org_a, make_deps(db_session, FakeS3({key: b"x"})))
    assert (await refs_of(data))[str(world.doc_a1)]["status"] == "unsafe_key"


async def test_external_avatar_url_is_kept_as_is(db_session: AsyncSession, world: World) -> None:
    await db_session.execute(
        update(User)
        .where(User.id == world.user_shared)
        .values(avatar_url="https://cdn.example.com/a.png")
    )
    await db_session.commit()
    data, _ = await export(world.org_a, make_deps(db_session, FakeS3(world.storage)))
    avatar = (await refs_of(data))[str(world.user_shared)]
    assert avatar["status"] == "external" and avatar["sha256"] is None


async def test_empty_keys_are_not_references(db_session: AsyncSession, world: World) -> None:
    await db_session.execute(update(User).values(avatar_url=None))
    await db_session.commit()
    data, _ = await export(world.org_a, make_deps(db_session, FakeS3(world.storage)))
    assert str(world.user_shared) not in await refs_of(data)


async def test_unreadable_object_is_a_problem(db_session: AsyncSession, world: World) -> None:
    storage = FakeS3(world.storage)
    storage.fail_keys.add(world.key_a("one.pdf"))
    deps = make_deps(db_session, storage)
    data, _ = await export(world.org_a, deps)
    assert (await refs_of(data))[str(world.doc_a1)]["status"] == "unreadable"
    assert any("could not be read" in w for w in open_archive(data).report.warnings)
    with pytest.raises(StrictExportError):
        await export(world.org_a, deps, ExportOptions(strict=True))


async def test_checksum_mismatch_is_reported_but_the_file_is_kept(
    db_session: AsyncSession, world: World
) -> None:
    storage = FakeS3({**world.storage, world.key_a("one.pdf"): b"different bytes now"})
    data, _ = await export(world.org_a, make_deps(db_session, storage))
    assert (await refs_of(data))[str(world.doc_a1)]["status"] == "stored"
    assert any("do not match the checksum" in w for w in open_archive(data).report.warnings)


async def test_storage_unavailable_marks_every_reference(
    db_session: AsyncSession, world: World
) -> None:
    deps = make_deps(db_session, None, storage_client=None)
    data, _ = await export(world.org_a, deps)
    statuses = {r["status"] for r in (await refs_of(data)).values()}
    assert statuses == {"unavailable"}
    assert any("object storage is not available" in w for w in open_archive(data).report.warnings)


async def test_detail_warnings_are_capped(
    db_session: AsyncSession, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(objects, "MAX_DETAIL_WARNINGS", 1)
    data, _ = await export(
        world.org_a,
        make_deps(db_session, FakeS3({})),
        ExportOptions(include_vectors=False),
    )
    detail = [w for w in open_archive(data).report.warnings if "stored file is missing" in w]
    assert len(detail) == 1
    summary = [w for w in open_archive(data).report.warnings if "were missing" in w]
    assert summary and summary[0].startswith("4 ")


async def test_changes_use_the_app_session_when_no_factory_is_given(
    db_session: AsyncSession, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from app.db import session as db_module
    from app.domains.portability.services.export import runner

    maker = async_sessionmaker(bind=db_session.bind, expire_on_commit=False)
    monkeypatch.setattr(db_module, "SessionLocal", maker)
    changes, truncated = await runner._changes(
        world.org_a, __import__("datetime").datetime.now(), None
    )
    assert changes == [] and not truncated


async def test_shared_key_is_read_once(db_session: AsyncSession, world: World) -> None:
    await set_key(db_session, world.doc_a2, world.key_a("one.pdf"))
    reads: list[str] = []

    class Counting(FakeS3):
        def get_object(self, **kwargs: object) -> dict[str, object]:
            reads.append(str(kwargs["Key"]))
            return super().get_object(**kwargs)  # type: ignore[arg-type]

    data, _ = await export(world.org_a, make_deps(db_session, Counting(world.storage)))
    refs = await refs_of(data)
    assert refs[str(world.doc_a1)]["sha256"] == refs[str(world.doc_a2)]["sha256"]
    assert reads.count(world.key_a("one.pdf")) == 1
