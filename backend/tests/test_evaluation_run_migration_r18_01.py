"""Migrations 20261216_0001 and 20261216_0002 (1.8.0, R18-01): the run data model."""

from __future__ import annotations

from contextlib import nullcontext
from importlib import util
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from app.db.base import NAMING_CONVENTION
from app.db.rls import TENANT_RLS_POLICY_NAME
from app.models.evaluation import EvaluationResult, EvaluationRun, EvaluationRunItem

VERSIONS = Path(__file__).resolve().parents[1] / "alembic" / "versions"


def _load(filename: str) -> ModuleType:
    spec = util.spec_from_file_location(f"migration_{filename[:13]}", VERSIONS / filename)
    assert spec is not None and spec.loader is not None
    module = util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _model() -> ModuleType:
    return _load("20261216_0001_evaluation_run_data_model.py")


def _indexes() -> ModuleType:
    return _load("20261216_0002_evaluation_results_indexes.py")


def _legacy_schema(connection: sa.Connection) -> None:
    """The tables as the previous release created them (only what the migration touches)."""
    metadata = sa.MetaData(naming_convention=NAMING_CONVENTION)
    uuid = sa.Uuid(as_uuid=True)
    sa.Table("organizations", metadata, sa.Column("id", uuid, primary_key=True))
    sa.Table(
        "evaluation_sets",
        metadata,
        sa.Column("id", uuid, primary_key=True),
        sa.Column("organization_id", uuid, nullable=False),
    )
    sa.Table("evaluation_dataset_versions", metadata, sa.Column("id", uuid, primary_key=True))
    sa.Table("evaluation_questions", metadata, sa.Column("id", uuid, primary_key=True))
    sa.Table(
        "evaluation_runs",
        metadata,
        sa.Column("id", uuid, primary_key=True),
        sa.Column("evaluation_set_id", uuid, nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'completed', 'failed')",
            name="evaluation_runs_status_allowed",
        ),
    )
    sa.Table(
        "evaluation_results",
        metadata,
        sa.Column("id", uuid, primary_key=True),
        sa.Column("evaluation_run_id", uuid, nullable=False),
        sa.Column("evaluation_question_id", uuid, nullable=False),
    )
    metadata.create_all(connection)


def _id(value: int) -> str:
    return f"{value:032x}"


def _seed(connection: sa.Connection) -> None:
    connection.execute(sa.text(f"INSERT INTO organizations VALUES ('{_id(1)}'), ('{_id(2)}')"))
    connection.execute(
        sa.text(
            f"INSERT INTO evaluation_sets VALUES ('{_id(11)}', '{_id(1)}'), ('{_id(12)}', '{_id(2)}')"
        )
    )
    connection.execute(sa.text(f"INSERT INTO evaluation_questions VALUES ('{_id(21)}')"))
    connection.execute(
        sa.text(
            "INSERT INTO evaluation_runs (id, evaluation_set_id, status) VALUES "
            f"('{_id(31)}', '{_id(11)}', 'completed'), ('{_id(32)}', '{_id(12)}', 'failed')"
        )
    )
    connection.execute(
        sa.text(
            "INSERT INTO evaluation_results VALUES "
            f"('{_id(41)}', '{_id(31)}', '{_id(21)}'), ('{_id(42)}', '{_id(32)}', '{_id(21)}')"
        )
    )


def test_revision_chain_and_model_parity() -> None:
    model, indexes = _model(), _indexes()
    assert (model.revision, model.down_revision) == ("20261216_0001", "20261215_0002")
    assert (indexes.revision, indexes.down_revision) == ("20261216_0002", "20261216_0001")
    assert set(model.RUN_COLUMN_NAMES) <= set(EvaluationRun.__table__.columns.keys())
    assert set(model.RESULT_COLUMN_NAMES) <= set(EvaluationResult.__table__.columns.keys())
    assert {c.name for c in EvaluationRunItem.__table__.columns} >= {
        "organization_id",
        "evaluation_run_id",
        "evaluation_question_id",
        "target_index",
        "trial",
        "question_hash",
        "status",
        "attempt",
        "error_code",
    }
    # The two columns that stay nullable during the expand phase (rolling deploy).
    assert EvaluationRun.__table__.c.organization_id.nullable
    assert EvaluationResult.__table__.c.organization_id.nullable
    assert not EvaluationRunItem.__table__.c.organization_id.nullable


def test_sqlite_round_trip_backfills_and_keeps_existing_rows() -> None:
    model, indexes = _model(), _indexes()
    engine = sa.create_engine("sqlite:///:memory:")
    with engine.begin() as connection:
        _legacy_schema(connection)
        _seed(connection)
        with Operations.context(MigrationContext.configure(connection)):
            model.upgrade()
            indexes.upgrade()
            inspector = sa.inspect(connection)
            run_columns = {c["name"] for c in inspector.get_columns("evaluation_runs")}
            assert set(model.RUN_COLUMN_NAMES) <= run_columns
            result_columns = {c["name"] for c in inspector.get_columns("evaluation_results")}
            assert set(model.RESULT_COLUMN_NAMES) <= result_columns
            assert "evaluation_run_items" in inspector.get_table_names()
            assert {i["name"] for i in inspector.get_indexes("evaluation_results")} >= {
                "idx_evaluation_results_org"
            }
            runs = dict(
                connection.execute(sa.text("SELECT id, organization_id FROM evaluation_runs")).all()
            )
            assert runs == {_id(31): _id(1), _id(32): _id(2)}
            results = dict(
                connection.execute(
                    sa.text("SELECT id, organization_id FROM evaluation_results")
                ).all()
            )
            assert results == {_id(41): _id(1), _id(42): _id(2)}
            row = connection.execute(
                sa.text("SELECT triggered_by, items_total, outcome FROM evaluation_runs LIMIT 1")
            ).one()
            assert tuple(row) == ("user", 0, None)
            # The widened status CHECK accepts the new values; unknown ones are rejected.
            connection.execute(sa.text("UPDATE evaluation_runs SET status = 'cancelling'"))
            with pytest.raises(sa.exc.IntegrityError):
                connection.execute(sa.text("UPDATE evaluation_runs SET status = 'bogus'"))

        with Operations.context(MigrationContext.configure(connection)):
            connection.execute(sa.text("UPDATE evaluation_runs SET status = 'cancelled'"))
            indexes.downgrade()
            model.downgrade()
            inspector = sa.inspect(connection)
            assert "evaluation_run_items" not in inspector.get_table_names()
            assert {c["name"] for c in inspector.get_columns("evaluation_runs")} == {
                "id",
                "evaluation_set_id",
                "status",
                "created_at",
            }
            assert {c["name"] for c in inspector.get_columns("evaluation_results")} == {
                "id",
                "evaluation_run_id",
                "evaluation_question_id",
            }
            statuses = {
                row[0] for row in connection.execute(sa.text("SELECT status FROM evaluation_runs"))
            }
            assert statuses == {"failed"}
            with pytest.raises(sa.exc.IntegrityError):
                connection.execute(sa.text("UPDATE evaluation_runs SET status = 'cancelling'"))


class _FakeBind:
    dialect = SimpleNamespace(name="postgresql")

    def __init__(self, scalar: Any = None) -> None:
        self._scalar = scalar
        self.executed: list[Any] = []

    def execute(self, statement: Any, params: Any = None) -> Any:
        self.executed.append(statement)
        text = str(statement)
        if "UPDATE evaluation_" in text:
            return SimpleNamespace(rowcount=0)
        return SimpleNamespace(scalar=lambda: self._scalar)


class _FakeOp:
    def __init__(self, scalar: Any = None) -> None:
        self.bind = _FakeBind(scalar)
        self.statements: list[str] = []
        self.calls: list[tuple[str, Any]] = []

    def get_bind(self) -> _FakeBind:
        return self.bind

    def f(self, name: str) -> str:
        return name

    def get_context(self) -> SimpleNamespace:
        return SimpleNamespace(autocommit_block=nullcontext)

    def execute(self, statement: str) -> None:
        self.statements.append(str(statement))

    def __getattr__(self, name: str) -> Any:
        return lambda *args, **kwargs: self.calls.append((name, args))


def test_postgresql_upgrade_uses_not_valid_constraints_and_strict_policies(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    model = _model()
    fake = _FakeOp()
    monkeypatch.setattr(model, "op", fake)
    model.upgrade()
    sql = "\n".join(fake.statements)
    assert fake.statements[0] == "SET LOCAL lock_timeout = '5s'"
    assert "ADD CONSTRAINT fk_evaluation_results_organization_id_organizations" in sql
    assert sql.count("NOT VALID") == sql.count("VALIDATE CONSTRAINT")
    for table in model.STRICT_TABLES:
        assert f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY" in sql
    # The backfill runs before the policies exist.
    assert sql.index("ENABLE ROW LEVEL SECURITY") > sql.index("VALIDATE CONSTRAINT")
    fake.statements.clear()
    model.downgrade()
    assert fake.statements[0].startswith("UPDATE evaluation_runs SET status = 'failed'")
    for table in model.STRICT_TABLES:
        assert f"DROP POLICY IF EXISTS {TENANT_RLS_POLICY_NAME} ON {table}" in fake.statements
    assert any("VALIDATE CONSTRAINT" in s for s in fake.statements)


@pytest.mark.parametrize("valid", [None, True, False])
def test_postgresql_index_revision_is_rerun_safe(
    monkeypatch: pytest.MonkeyPatch, valid: bool | None
) -> None:
    indexes = _indexes()
    fake = _FakeOp(scalar=valid)
    monkeypatch.setattr(indexes, "op", fake)
    indexes.upgrade()
    dropped = [s for s in fake.statements if s.startswith("DROP INDEX CONCURRENTLY")]
    assert bool(dropped) is (valid is False)
    added = [s for s in fake.statements if "UNIQUE USING INDEX" in s]
    assert bool(added) is (valid is not True)
    created = [call for call in fake.calls if call[0] == "create_index"]
    assert len(created) == 2
    fake.statements.clear()
    fake.calls.clear()
    indexes.downgrade()
    assert any("DROP INDEX CONCURRENTLY IF EXISTS" in s for s in fake.statements)
    assert ("drop_constraint", ("uq_evaluation_results_run_item_id", "evaluation_results")) in [
        (name, args) for name, args in fake.calls
    ]
