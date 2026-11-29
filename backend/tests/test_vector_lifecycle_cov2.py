from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from ingestion_golden_support import (
    IngestionEnv,
    ingestion_env,  # noqa: F401  (fixture)
)
from sqlalchemy import select
from vector_index_support import (
    ALIAS,
    NEW_MODEL,
    NEW_SIZE,
    VectorIndexEnv,
    make_vector_index_env,
)

from app.clients import qdrant_client as qdrant_module
from app.core.config import settings
from app.db.tenant_context import tenant_context_scope
from app.domains.vector_index.repositories import generations as generation_repo
from app.domains.vector_index.services import (
    generation_service,
    lifecycle_service,
    qdrant_ops,
    reindex_service,
)
from app.domains.vector_index.services.lifecycle_service import VectorIndexLifecycleError
from app.domains.vector_index.services.startup import reconcile_on_startup
from app.models.document import DocumentChunk


@pytest.fixture
def vi(
    ingestion_env: IngestionEnv,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> Any:
    yield from make_vector_index_env(ingestion_env, monkeypatch)


def _code(vi: VectorIndexEnv, coro: Any) -> str:
    with pytest.raises(VectorIndexLifecycleError) as excinfo:
        vi.run(coro)
    return str(excinfo.value.code)


def test_naive_timestamps_are_treated_as_utc() -> None:
    assert lifecycle_service._aware(None) is None
    naive = datetime(2030, 1, 2, 3, 4, 5)
    assert lifecycle_service._aware(naive) == naive.replace(tzinfo=UTC)
    aware = datetime(2030, 1, 2, tzinfo=UTC)
    assert lifecycle_service._aware(aware) is aware


def test_adopt_refuses_when_generations_exist_but_none_is_active(vi: VectorIndexEnv) -> None:
    vi.adopt_and_register()
    vi.run(lifecycle_service.set_state(vi.generations()[1].id, state="retired"))
    assert _code(vi, lifecycle_service.adopt()) == "already_registered"


def test_set_state_on_an_unknown_generation_fails(vi: VectorIndexEnv) -> None:
    assert _code(vi, lifecycle_service.set_state(uuid4(), state="failed")) == "generation_missing"


def test_move_alias_rolls_back_when_a_generation_row_vanished(vi: VectorIndexEnv) -> None:
    vi.adopt_and_register()
    rows = vi.generations()
    ghost = SimpleNamespace(id=uuid4(), collection_name=rows[2].collection_name)
    code = _code(
        vi,
        lifecycle_service._move_alias(alias=ALIAS, to_row=ghost, from_row=rows[1]),  # type: ignore[arg-type]
    )
    assert code == "generation_missing"
    assert vi.client.aliases == {ALIAS: settings.qdrant_collection}
    assert vi.generations()[1].state == "active"


def test_swap_refuses_a_generation_that_fails_verification(vi: VectorIndexEnv) -> None:
    vi.seed_indexed("doc")
    vi.adopt_and_register()  # generation 2 is empty: the indexed document is missing from it
    vi.run(lifecycle_service.set_state(vi.generations()[2].id, state="verifying"))
    code = _code(vi, lifecycle_service.swap(dry_run=False))
    assert code != "not_verified"
    assert vi.client.aliases == {ALIAS: settings.qdrant_collection}
    assert vi.generations()[1].state == "active"


def test_build_refuses_a_generation_that_is_not_building(vi: VectorIndexEnv) -> None:
    vi.adopt_and_register()
    assert _code(vi, reindex_service._start(1)) == "not_building"


def test_build_reads_parent_text_for_child_chunks(vi: VectorIndexEnv) -> None:
    seeded = vi.seed_indexed("parents")

    async def _link() -> tuple[Any, Any]:
        async with vi.env.factory() as session:
            chunks = list(
                (
                    await session.execute(
                        select(DocumentChunk)
                        .where(DocumentChunk.document_id == seeded.document_id)
                        .order_by(DocumentChunk.chunk_index)
                    )
                ).scalars()
            )
            parent, child = chunks[0], chunks[1]
            child.parent_chunk_id = parent.id
            await session.commit()
            return parent.id, child.id

    parent_id, child_id = vi.run(_link())

    async def _read() -> Any:
        with tenant_context_scope(seeded.organization_id):
            return await reindex_service._read_rows(seeded.document_id)

    rows, parents = vi.run(_read())
    assert {row.id for row in rows} >= {parent_id, child_id}
    assert set(parents) == {child_id}
    assert parents[child_id]


def test_build_fails_when_the_target_point_count_differs(
    vi: VectorIndexEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    vi.seed_indexed("count")
    vi.adopt_and_register()

    async def _wrong_count(*_a: Any, **_k: Any) -> int:
        return 0

    monkeypatch.setattr(reindex_service, "_count_target", _wrong_count)
    with pytest.raises(reindex_service.VectorIndexBuildError, match="holds 0 points"):
        vi.build()


def test_startup_keeps_the_pending_outcome_when_registration_fails(
    vi: VectorIndexEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    vi.enable_alias()
    vi.run(lifecycle_service.adopt())
    vi.configure_model(NEW_MODEL, NEW_SIZE)

    async def _boom(**_kwargs: Any) -> None:
        raise RuntimeError("qdrant unavailable")

    monkeypatch.setattr(lifecycle_service, "register_building", _boom)
    assert vi.run(reconcile_on_startup()) == "pending"
    assert set(vi.generations()) == {1}


def test_read_collection_stays_on_the_adopted_collection_until_a_swap(vi: VectorIndexEnv) -> None:
    legacy = generation_service.RegistrySnapshot(
        alias=None, active=None, building=None, delete_collections=()
    )
    assert legacy.read_collection == settings.qdrant_collection
    assert vi.run(generation_service.resolve_read_collection()) == settings.qdrant_collection

    vi.adopt_and_register()
    generation_service.registry.invalidate()
    assert vi.run(generation_service.resolve_read_collection()) == settings.qdrant_collection
    assert vi.generations()[2].state == "building"


def test_generation_lookup_by_number(vi: VectorIndexEnv) -> None:
    vi.adopt_and_register()

    async def _lookup() -> tuple[Any, Any]:
        async with vi.env.factory() as session:
            found = await generation_repo.get_generation(session, alias_name=ALIAS, generation=2)
            missing = await generation_repo.get_generation(session, alias_name=ALIAS, generation=9)
            return found, missing

    found, missing = vi.run(_lookup())
    assert found is not None and found.generation == 2
    assert missing is None


def test_qdrant_ops_client_initialises_lazily(monkeypatch: pytest.MonkeyPatch) -> None:
    sentinel = object()
    monkeypatch.setattr(qdrant_module, "qdrant_client", None)

    def _init() -> None:
        qdrant_module.qdrant_client = sentinel

    monkeypatch.setattr(qdrant_module, "init_qdrant", _init)
    assert qdrant_ops._client() is sentinel

    monkeypatch.setattr(qdrant_module, "qdrant_client", None)
    monkeypatch.setattr(qdrant_module, "init_qdrant", lambda: None)
    with pytest.raises(RuntimeError, match="Qdrant client is not initialized"):
        qdrant_ops._client()
