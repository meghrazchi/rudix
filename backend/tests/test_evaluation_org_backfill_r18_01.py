"""Batched, repeatable organization backfill of runs and results (1.8.0, R18-01)."""

from __future__ import annotations

import importlib.util
import io
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
import sqlalchemy as sa

from app.domains.evaluations.org_backfill import (
    BackfillCounts,
    backfill_one_batch,
    backfill_organization_ids,
)


def _schema(connection: sa.Connection) -> None:
    for statement in (
        "CREATE TABLE evaluation_sets (id TEXT PRIMARY KEY, organization_id TEXT NOT NULL)",
        "CREATE TABLE evaluation_runs (id TEXT PRIMARY KEY, evaluation_set_id TEXT, "
        "organization_id TEXT)",
        "CREATE TABLE evaluation_results (id TEXT PRIMARY KEY, evaluation_run_id TEXT, "
        "organization_id TEXT)",
        "INSERT INTO evaluation_sets VALUES ('s1', 'org1'), ('s2', 'org2')",
    ):
        connection.execute(sa.text(statement))


def _fill(connection: sa.Connection, runs: int, results_per_run: int) -> None:
    for number in range(runs):
        set_id = "s1" if number % 2 == 0 else "s2"
        connection.execute(
            sa.text("INSERT INTO evaluation_runs (id, evaluation_set_id) VALUES (:id, :s)"),
            {"id": f"r{number}", "s": set_id},
        )
        for item in range(results_per_run):
            connection.execute(
                sa.text("INSERT INTO evaluation_results (id, evaluation_run_id) VALUES (:id, :r)"),
                {"id": f"x{number}-{item}", "r": f"r{number}"},
            )


def test_backfill_copies_the_dataset_organization_in_small_batches() -> None:
    engine = sa.create_engine("sqlite://")
    with engine.begin() as connection:
        _schema(connection)
        _fill(connection, runs=5, results_per_run=3)
        counts = backfill_organization_ids(connection, batch_size=2)
        assert counts == BackfillCounts(runs=5, results=15)
        rows = connection.execute(sa.text("SELECT id, organization_id FROM evaluation_runs")).all()
        assert {r[0]: r[1] for r in rows} == {
            "r0": "org1",
            "r1": "org2",
            "r2": "org1",
            "r3": "org2",
            "r4": "org1",
        }
        results = connection.execute(
            sa.text("SELECT evaluation_run_id, organization_id FROM evaluation_results")
        ).all()
        by_run = {"r0": "org1", "r1": "org2", "r2": "org1", "r3": "org2", "r4": "org1"}
        assert all(by_run[run] == org for run, org in results)


def test_backfill_is_repeatable_and_leaves_set_values_alone() -> None:
    engine = sa.create_engine("sqlite://")
    with engine.begin() as connection:
        _schema(connection)
        _fill(connection, runs=2, results_per_run=1)
        connection.execute(
            sa.text("UPDATE evaluation_runs SET organization_id = 'kept' WHERE id = 'r0'")
        )
        assert backfill_organization_ids(connection) == BackfillCounts(runs=1, results=2)
        assert backfill_organization_ids(connection) == BackfillCounts(runs=0, results=0)
        kept = connection.execute(
            sa.text("SELECT organization_id FROM evaluation_runs WHERE id = 'r0'")
        ).scalar_one()
        assert kept == "kept"


def test_rows_without_a_parent_are_skipped_and_the_loop_ends() -> None:
    engine = sa.create_engine("sqlite://")
    with engine.begin() as connection:
        _schema(connection)
        connection.execute(
            sa.text("INSERT INTO evaluation_runs (id, evaluation_set_id) VALUES ('lost', 'gone')")
        )
        connection.execute(
            sa.text("INSERT INTO evaluation_results (id, evaluation_run_id) VALUES ('x', 'lost')")
        )
        assert backfill_organization_ids(connection, batch_size=1) == BackfillCounts(0, 0)
        assert (
            connection.execute(
                sa.text("SELECT organization_id FROM evaluation_results")
            ).scalar_one()
            is None
        )


def test_batch_size_must_be_positive() -> None:
    engine = sa.create_engine("sqlite://")
    with engine.begin() as connection, pytest.raises(ValueError):
        backfill_organization_ids(connection, batch_size=0)


def test_one_batch_touches_at_most_batch_size_rows_per_table() -> None:
    engine = sa.create_engine("sqlite://")
    with engine.begin() as connection:
        _schema(connection)
        _fill(connection, runs=3, results_per_run=2)
        assert backfill_one_batch(connection, batch_size=2) == BackfillCounts(runs=2, results=2)
        assert backfill_one_batch(connection, batch_size=2) == BackfillCounts(runs=1, results=2)
        assert backfill_one_batch(connection, batch_size=2) == BackfillCounts(runs=0, results=2)
        assert backfill_one_batch(connection, batch_size=2) == BackfillCounts(runs=0, results=0)


async def test_operator_script_backfills_through_the_session_scope(tmp_path: Path) -> None:
    from contextlib import asynccontextmanager

    from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

    spec = importlib.util.spec_from_file_location(
        "backfill_evaluation_organization_under_test",
        Path(__file__).resolve().parents[1] / "scripts" / "backfill_evaluation_organization.py",
    )
    assert spec is not None and spec.loader is not None
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'b.db'}")
    async with engine.begin() as connection:
        await connection.run_sync(lambda sync: (_schema(sync), _fill(sync, 2, 2)))

    @asynccontextmanager
    async def scope() -> AsyncIterator[AsyncSession]:
        async with AsyncSession(engine) as session:
            yield session

    out = io.StringIO()
    assert await script.run(["--batch-size", "3"], session_scope=scope, out=out) == 0
    assert out.getvalue().strip() == "runs_updated=2 results_updated=4"
    with pytest.raises(SystemExit):
        await script.run(["--batch-size", "0"], session_scope=scope, out=out)
    await engine.dispose()
