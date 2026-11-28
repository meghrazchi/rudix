"""Guarded ``drop-retired``: comparisons with the active generation (R10-02).

The Qdrant operations are fakes (``qdrant_ops`` functions replaced); generation rows live in
a list that ``list_rows`` and ``set_state`` read and change. One test runs the real flow on
the in-memory Qdrant client and SQLite through the CLI.
"""

from __future__ import annotations

import asyncio
import importlib.util
import io
import json
from collections.abc import Iterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from ingestion_golden_support import (
    IngestionEnv,
    ingestion_env,  # noqa: F401  (fixture)
)
from vector_index_support import ALIAS, VectorIndexEnv, make_vector_index_env

from app.core.config import settings
from app.domains.vector_index.services import lifecycle_service, qdrant_ops
from app.domains.vector_index.services import retired_drop_checks as checks
from app.models.vector_index import VectorIndexGeneration

NOW = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
GRACE = 72
SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "vector_index.py"


class FakeQdrant:
    def __init__(self) -> None:
        self.counts: dict[str, int] = {}
        self.filtered: dict[str, int] = {}
        self.alias: str | None = None
        self.deleted: list[str] = []

    async def alias_target(self, alias: str) -> str | None:
        return self.alias

    async def collection_point_count(self, name: str) -> int | None:
        return self.counts.get(name)

    async def count_points(self, name: str, *, index_versions: Any) -> int:
        return self.filtered.get(name, self.counts.get(name, 0))

    async def delete_collection(self, name: str) -> None:
        self.deleted.append(name)
        self.counts.pop(name, None)


class Store:
    def __init__(self) -> None:
        self.rows: list[VectorIndexGeneration] = []
        self.expected = 1000
        self.last_indexed: datetime | None = None

    def add(self, generation: int, state: str, **values: Any) -> VectorIndexGeneration:
        row = VectorIndexGeneration(
            id=uuid4(),
            alias_name=ALIAS,
            collection_name=f"docs_v{generation}",
            embedding_model="m",
            vector_size=8,
            distance="cosine",
            generation=generation,
            state=state,
            **values,
        )
        self.rows.append(row)
        return row


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[Store, FakeQdrant]]:
    store, qdrant = Store(), FakeQdrant()
    monkeypatch.setattr(settings, "qdrant_collection_alias", ALIAS)
    monkeypatch.setattr(settings, "qdrant_retired_grace_hours", GRACE)
    for name in ("alias_target", "collection_point_count", "count_points", "delete_collection"):
        monkeypatch.setattr(qdrant_ops, name, getattr(qdrant, name))

    async def _list_rows(alias: str) -> list[VectorIndexGeneration]:
        return list(store.rows)

    async def _set_state(row_id: Any, **values: Any) -> None:
        row = next(r for r in store.rows if r.id == row_id)
        for key, value in values.items():
            setattr(row, key, value)

    class _Session:
        async def rollback(self) -> None:
            return None

    @asynccontextmanager
    async def _maintenance() -> Any:
        yield _Session()

    async def _expected(session: Any, *, index_versions: Any) -> int:
        return store.expected

    async def _last(session: Any, *, generation_id: Any) -> datetime | None:
        return store.last_indexed

    monkeypatch.setattr(lifecycle_service, "list_rows", _list_rows)
    monkeypatch.setattr(lifecycle_service, "set_state", _set_state)
    monkeypatch.setattr(lifecycle_service, "_maintenance", _maintenance)
    monkeypatch.setattr(checks.repo, "expected_points", _expected)
    monkeypatch.setattr(checks.repo, "last_indexed_at", _last)
    yield store, qdrant


def _swapped(store: Store, qdrant: FakeQdrant, *, active_points: int = 1000) -> None:
    """Generation 1 retired by a swap to generation 2 four days ago; grace has passed."""
    moment = NOW - timedelta(days=4)
    store.add(1, "retired", indexed_points=1000, retire_after=moment + timedelta(hours=GRACE))
    store.add(
        2,
        "active",
        expected_points=1000,
        indexed_points=1000,
        activated_at=moment,
        updated_at=moment,
    )
    qdrant.alias = "docs_v2"
    qdrant.counts.update({"docs_v1": 1000, "docs_v2": active_points})


def _drop(**kwargs: Any) -> tuple[list[int], list[checks.DropDecision]]:
    decisions: list[checks.DropDecision] = []
    dropped = asyncio.run(lifecycle_service.drop_retired(now=NOW, decisions=decisions, **kwargs))
    return dropped, decisions


def _by_name(decision: checks.DropDecision) -> dict[str, checks.DropCheck]:
    return {check.name: check for check in decision.checks}


def test_dry_run_reports_every_check_and_deletes_nothing(fake: tuple[Store, FakeQdrant]) -> None:
    store, qdrant = fake
    _swapped(store, qdrant)
    dropped, decisions = _drop()
    assert dropped == [1]
    assert qdrant.deleted == [] and store.rows[0].state == "retired"
    [decision] = decisions
    assert decision.allowed and decision.as_dict()["allowed"] is True
    assert list(_by_name(decision)) == ["active_verified", "point_ratio", "active_fresh"]
    assert "recorded 1000/1000" in _by_name(decision)["active_verified"].detail
    assert "active 1000 points, retired 1000 points" in _by_name(decision)["point_ratio"].detail


def test_plan_drop_retired_lists_decisions_and_changes_nothing(
    fake: tuple[Store, FakeQdrant],
) -> None:
    store, qdrant = fake
    _swapped(store, qdrant, active_points=970)
    planned = asyncio.run(lifecycle_service.plan_drop_retired(now=NOW))
    assert [(d.generation, d.allowed, d.failed) for d in planned] == [(1, False, ["point_ratio"])]
    accepted = asyncio.run(lifecycle_service.plan_drop_retired(now=NOW, min_ratio=0.95))
    assert [d.allowed for d in accepted] == [True]
    assert qdrant.deleted == [] and store.rows[0].state == "retired"


def test_low_ratio_refuses(fake: tuple[Store, FakeQdrant]) -> None:
    store, qdrant = fake
    _swapped(store, qdrant, active_points=970)
    dropped, decisions = _drop(dry_run=False)
    assert dropped == [] and qdrant.deleted == []
    assert decisions[0].failed == ["point_ratio"]
    assert store.rows[0].state == "retired"
    # A lower ratio chosen by the operator accepts the same counts.
    assert _drop(dry_run=False, min_ratio=0.95)[0] == [1]


def test_ratio_uses_the_recorded_count_when_the_collection_is_gone(
    fake: tuple[Store, FakeQdrant],
) -> None:
    store, qdrant = fake
    _swapped(store, qdrant, active_points=500)
    del qdrant.counts["docs_v1"]
    _, decisions = _drop()
    assert "retired 1000 points" in _by_name(decisions[0])["point_ratio"].detail
    assert decisions[0].failed == ["point_ratio"]


def test_unverified_active_refuses(fake: tuple[Store, FakeQdrant]) -> None:
    store, qdrant = fake
    _swapped(store, qdrant)
    active = store.rows[1]
    active.indexed_points = 990  # recorded verification did not match
    qdrant.filtered["docs_v2"] = 990  # and the live comparison does not either
    dropped, decisions = _drop(dry_run=False)
    assert dropped == [] and qdrant.deleted == []
    assert decisions[0].failed == ["active_verified"]
    assert "live 990/1000" in _by_name(decisions[0])["active_verified"].detail

    active.error_code = "point_count_mismatch"
    qdrant.filtered["docs_v2"] = 1000
    assert _drop()[1][0].failed == ["active_verified"]


def test_adopted_active_is_verified_live(fake: tuple[Store, FakeQdrant]) -> None:
    store, qdrant = fake
    _swapped(store, qdrant)
    store.rows[1].expected_points = store.rows[1].indexed_points = None
    assert _drop()[0] == [1]
    store.expected = 999
    assert _drop()[1][0].failed == ["active_verified"]


def test_stale_active_refuses(fake: tuple[Store, FakeQdrant]) -> None:
    store, qdrant = fake
    _swapped(store, qdrant)
    earlier = NOW - timedelta(days=5)
    store.rows[1].activated_at = store.rows[1].updated_at = earlier
    _, decisions = _drop()
    assert decisions[0].failed == ["active_fresh"]
    store.last_indexed = NOW - timedelta(hours=1)  # a write after the retirement
    assert _drop()[0] == [1]


def test_success_deletes_marks_dropped_and_rerun_is_idempotent(
    fake: tuple[Store, FakeQdrant],
) -> None:
    store, qdrant = fake
    _swapped(store, qdrant)
    store.add(3, "retired", indexed_points=1000, retire_after=NOW - timedelta(hours=1))
    qdrant.counts["docs_v3"] = 2000  # far larger than the active one: refused
    dropped, decisions = _drop(dry_run=False)
    assert dropped == [1]
    assert [d.allowed for d in decisions] == [True, False]
    assert qdrant.deleted == ["docs_v1"]
    assert [row.state for row in store.rows] == ["dropped", "active", "retired"]

    again, decisions = _drop(dry_run=False)
    assert again == [] and qdrant.deleted == ["docs_v1"]
    assert [d.generation for d in decisions] == [3]


def test_guards_stay_alias_target_and_legacy_mode(
    fake: tuple[Store, FakeQdrant], monkeypatch: pytest.MonkeyPatch
) -> None:
    store, qdrant = fake
    _swapped(store, qdrant)
    qdrant.alias = "docs_v1"  # the alias still points at the retired collection
    assert _drop(dry_run=False) == ([], [])
    assert qdrant.deleted == []

    monkeypatch.setattr(settings, "qdrant_collection_alias", None)
    with pytest.raises(lifecycle_service.VectorIndexLifecycleError) as excinfo:
        _drop(dry_run=False)
    assert excinfo.value.code == "legacy_mode"


def test_no_active_generation_refuses(fake: tuple[Store, FakeQdrant]) -> None:
    store, qdrant = fake
    store.add(1, "retired", indexed_points=10, retire_after=NOW - timedelta(hours=1))
    qdrant.counts["docs_v1"] = 10
    _, decisions = _drop()
    assert decisions[0].failed == ["active_verified", "point_ratio", "active_fresh"]


def test_min_ratio_is_validated(fake: tuple[Store, FakeQdrant]) -> None:
    with pytest.raises(ValueError):
        _drop(min_ratio=0)
    with pytest.raises(ValueError):
        _drop(min_ratio=1.5)


def test_check_helpers_on_missing_values() -> None:
    retired = checks.RetiredEvidence(1, "c", None, None, None)
    active = checks.ActiveEvidence(2, "active", None, 5, 5, 5, 5, 5, None)
    assert checks.check_point_ratio(active, retired, min_ratio=0.98).detail == (
        "retired point count unavailable"
    )
    assert not checks.check_active_fresh(active, retired).passed
    assert checks.aware(datetime(2026, 1, 1)) == datetime(2026, 1, 1, tzinfo=UTC)
    assert checks.aware(None) is None


def _load_cli() -> Any:
    spec = importlib.util.spec_from_file_location("script_vector_index_drop", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _cli_lines(*argv: str) -> tuple[int, list[dict[str, Any]]]:
    out = io.StringIO()
    code = asyncio.run(_load_cli().run(list(argv), out=out))
    return code, [json.loads(line) for line in out.getvalue().splitlines() if line.strip()]


def test_cli_prints_the_plan_and_exits_one_on_refusal(
    fake: tuple[Store, FakeQdrant], monkeypatch: pytest.MonkeyPatch
) -> None:
    store, qdrant = fake
    _swapped(store, qdrant, active_points=970)
    monkeypatch.setattr(lifecycle_service, "now_utc", lambda: NOW)
    code, lines = _cli_lines("drop-retired")
    assert code == 1
    assert lines[0]["decision"]["allowed"] is False
    assert lines[-1] == {"generations": [], "mode": "DRY RUN"}

    code, lines = _cli_lines("drop-retired", "--min-ratio", "0.9")
    assert code == 0 and lines[-1] == {"generations": [1], "mode": "DRY RUN"}
    assert qdrant.deleted == []
    code, lines = _cli_lines("drop-retired", "--min-ratio", "0.9", "--yes")
    assert code == 0 and lines[-1] == {"generations": [1], "mode": "APPLY"}
    assert qdrant.deleted == ["docs_v1"]

    with pytest.raises(SystemExit) as excinfo:
        _load_cli()._parse_args(["drop-retired", "--min-ratio", "2"])
    assert excinfo.value.code == 2


@pytest.fixture
def vi(
    ingestion_env: IngestionEnv,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> Any:
    yield from make_vector_index_env(ingestion_env, monkeypatch)


def test_real_flow_refuses_when_active_points_are_missing(
    vi: VectorIndexEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    vi.seed_indexed("doc")
    gen2 = vi.adopt_and_register()
    assert vi.build().verify.passed
    vi.run(lifecycle_service.swap(dry_run=False))
    later = datetime.now(UTC) + timedelta(hours=settings.qdrant_retired_grace_hours + 1)

    decisions: list[checks.DropDecision] = []
    assert vi.run(lifecycle_service.drop_retired(now=later, decisions=decisions)) == [1]
    assert decisions[0].allowed

    # Points lost from the active collection: refused, nothing deleted.
    vi.client.points(gen2.collection_name).clear()
    decisions.clear()
    dropped = vi.run(lifecycle_service.drop_retired(dry_run=False, now=later, decisions=decisions))
    assert dropped == []
    assert set(decisions[0].failed) >= {"point_ratio"}
    assert settings.qdrant_collection not in vi.client.deleted_collections
    assert vi.generations()[1].state == "retired"
    assert vi.run(qdrant_ops.collection_point_count("missing_collection")) is None
