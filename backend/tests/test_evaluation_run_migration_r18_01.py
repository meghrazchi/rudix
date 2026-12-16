"""Migrations 20261216_0001 and 20261216_0002 (1.8.0, R18-01): the run data model."""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager
from importlib import util
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CheckConstraint, CreateTable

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


def _backfill_rls() -> ModuleType:
    return _load("20261216_0002_evaluation_run_backfill_indexes_rls.py")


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
    model, second = _model(), _backfill_rls()
    assert (model.revision, model.down_revision) == ("20261216_0001", "20261215_0002")
    assert (second.revision, second.down_revision) == ("20261216_0002", "20261216_0001")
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


def _model_names() -> set[str]:
    names: set[str] = set()
    for model in (EvaluationRun, EvaluationRunItem, EvaluationResult):
        table = model.__table__
        ddl = str(CreateTable(table).compile(dialect=postgresql.dialect()))
        names.update(re.findall(r"CONSTRAINT (\w+)", ddl))
        # SQLAlchemy shortens an over-long convention name with a hash on compile, which hides
        # the problem; measure the full name too.
        names.update(
            str(c.name) for c in table.constraints if isinstance(c, CheckConstraint) and c.name
        )
        names.update(index.name for index in table.indexes if index.name)
        names.update(str(fk.name) for fk in table.foreign_keys if fk.name)
    return names


def _migration_names() -> set[str]:
    model, second = _model(), _backfill_rls()
    names = {
        model.OLD_STATUS_CHECK,
        model.RUN_UNIQUE,
        second.UNIQUE,
        second.ORG_INDEX,
        *second.RESULT_FKS,
        *(name for name, _condition in model.RUN_CHECKS),
        *(name for name, *_rest in model.RUN_FKS),
        *(name for name, *_rest in model.RESULT_FKS),
        *(name for name, _columns in model.RUN_INDEXES),
    }
    for _table, name, _parent, _key in model.FILL_FUNCTIONS:
        names.update({f"trg_{name}_fill_organization_id", f"{name}_fill_organization_id"})
    return names


def test_every_identifier_fits_the_postgresql_limit() -> None:
    # PostgreSQL silently truncates a longer name on create, and then drop_constraint by the
    # full name fails (IdentifierError), which broke a downgrade once.
    too_long = sorted(n for n in _model_names() | _migration_names() if len(n) > 63)
    assert too_long == []
    # Migration and model agree on the names of the constraints they share.
    assert set(_backfill_rls().RESULT_FKS) <= _model_names()
    assert {name for name, *_rest in _model().RUN_FKS} <= _model_names()


def test_sqlite_round_trip_backfills_and_keeps_existing_rows() -> None:
    model, second = _model(), _backfill_rls()
    engine = sa.create_engine("sqlite:///:memory:")
    with engine.begin() as connection:
        _legacy_schema(connection)
        _seed(connection)
        with Operations.context(MigrationContext.configure(connection)):
            model.upgrade()
            second.upgrade()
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
            second.downgrade()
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


class _FakeResult:
    def __init__(self, rowcount: int = 0, scalar: Any = None) -> None:
        self.rowcount = rowcount
        self._scalar = scalar

    def scalar(self) -> Any:
        return self._scalar


class _FakeBind:
    dialect = SimpleNamespace(name="postgresql")

    def __init__(self, scalar: Any = None, batches: int = 0) -> None:
        self._scalar = scalar
        self._batches = batches
        self.log: list[str] = []

    def execute(self, statement: Any, params: Any = None) -> _FakeResult:
        text = str(statement)
        self.log.append(text)
        if "UPDATE evaluation_" in text:
            if self._batches > 0:
                self._batches -= 1
                return _FakeResult(rowcount=5)
            return _FakeResult(rowcount=0)
        return _FakeResult(scalar=self._scalar)


class _FakeOp:
    def __init__(self, scalar: Any = None, batches: int = 0) -> None:
        self.bind = _FakeBind(scalar, batches)
        self.statements: list[str] = []
        self.calls: list[tuple[str, Any]] = []
        self.events: list[str] = []

    def get_bind(self) -> _FakeBind:
        return self.bind

    def f(self, name: str) -> str:
        return name

    def get_context(self) -> SimpleNamespace:
        @contextmanager
        def block() -> Iterator[None]:
            self.events.append("autocommit:begin")
            yield
            self.events.append("autocommit:end")

        return SimpleNamespace(autocommit_block=block)

    def execute(self, statement: str) -> None:
        self.statements.append(str(statement))
        self.events.append(str(statement))

    def __getattr__(self, name: str) -> Any:
        def record(*args: Any, **kwargs: Any) -> None:
            self.calls.append((name, args))
            self.events.append(name)

        return record


def test_postgresql_schema_revision_is_transactional_with_triggers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    model = _model()
    fake = _FakeOp()
    monkeypatch.setattr(model, "op", fake)
    model.upgrade()
    sql = "\n".join(fake.statements)
    assert fake.statements[0] == "SET LOCAL lock_timeout = '5s'"
    assert "autocommit:begin" not in fake.events
    # Large-table foreign keys are added NOT VALID and validated by the next revision.
    assert "ADD CONSTRAINT fk_evaluation_results_organization_id_organizations" in sql
    assert "VALIDATE CONSTRAINT fk_evaluation_results" not in sql
    for table, name in (
        ("evaluation_runs", "evaluation_runs"),
        ("evaluation_results", "evaluation_results"),
    ):
        assert f"CREATE TRIGGER trg_{name}_fill_organization_id BEFORE INSERT ON {table}" in sql
    assert "ROW LEVEL SECURITY" not in sql
    fake.statements.clear()
    model.downgrade()
    assert fake.statements[0].startswith("UPDATE evaluation_runs SET status = 'failed'")
    assert "DROP TRIGGER IF EXISTS trg_evaluation_results_fill_organization_id" in "".join(
        fake.statements
    )
    assert any(call[0] == "drop_table" for call in fake.calls)


def test_postgresql_backfill_revision_commits_per_batch_then_validates_then_enforces(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    second = _backfill_rls()
    fake = _FakeOp(scalar=None, batches=2)
    monkeypatch.setattr(second, "op", fake)
    second.upgrade()
    events = fake.events
    begin, end = events.index("autocommit:begin"), events.index("autocommit:end")
    inside = events[begin:end]
    assert any("VALIDATE CONSTRAINT" in e for e in inside)
    assert any("CREATE UNIQUE INDEX" in e or e == "create_index" for e in inside)
    assert any("UNIQUE USING INDEX" in e for e in inside)
    updates = [entry for entry in fake.bind.log if "UPDATE evaluation_" in entry]
    assert len(updates) == 2 + 1 + 1  # two full runs batches then an empty one, results once
    after = events[end:]
    for table in second.STRICT_TABLES:
        assert f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY" in after
    assert not any("ROW LEVEL SECURITY" in e for e in events[:begin])


@pytest.mark.parametrize("valid", [None, True, False])
def test_postgresql_backfill_revision_is_rerun_safe(
    monkeypatch: pytest.MonkeyPatch, valid: bool | None
) -> None:
    second = _backfill_rls()
    fake = _FakeOp(scalar=valid)
    monkeypatch.setattr(second, "op", fake)
    second.upgrade()
    dropped = [s for s in fake.statements if s.startswith("DROP INDEX CONCURRENTLY")]
    assert bool(dropped) is (valid is False)
    added = [s for s in fake.statements if "UNIQUE USING INDEX" in s]
    assert bool(added) is (valid is not True)
    assert len([c for c in fake.calls if c[0] == "create_index"]) == 2


def test_postgresql_downgrade_turns_rls_off_and_is_retry_safe(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    second = _backfill_rls()
    fake = _FakeOp()
    monkeypatch.setattr(second, "op", fake)
    second.downgrade()
    sql = fake.statements
    for table in second.STRICT_TABLES:
        assert f"DROP POLICY IF EXISTS {TENANT_RLS_POLICY_NAME} ON {table}" in sql
        assert f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY" in sql
        assert f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY" in sql
    assert (
        "ALTER TABLE evaluation_results DROP CONSTRAINT IF EXISTS uq_evaluation_results_run_item_id"
        in sql
    )
    assert 'DROP INDEX CONCURRENTLY IF EXISTS "idx_evaluation_results_org"' in sql
    assert not [c for c in fake.calls if c[0] in ("drop_constraint", "drop_index")]
