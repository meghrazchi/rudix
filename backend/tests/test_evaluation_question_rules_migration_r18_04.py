"""Migration 20261216_0003 (1.8.0, R18-04): evaluation question rule columns."""

from __future__ import annotations

import json
from importlib import util
from pathlib import Path
from types import ModuleType

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from app.models.evaluation import EvaluationQuestion

VERSIONS = Path(__file__).resolve().parents[1] / "alembic" / "versions"


def _migration() -> ModuleType:
    path = VERSIONS / "20261216_0003_evaluation_question_rules.py"
    spec = util.spec_from_file_location("migration_20261216_0003", path)
    assert spec is not None and spec.loader is not None
    module = util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _id(value: int) -> str:
    return f"{value:032x}"


def _legacy(connection: sa.Connection) -> None:
    connection.execute(
        sa.text(
            "CREATE TABLE evaluation_questions (id CHAR(32) PRIMARY KEY, "
            "expected_document_id CHAR(32), expected_page_number INTEGER, question TEXT)"
        )
    )
    connection.execute(
        sa.text(
            "INSERT INTO evaluation_questions VALUES "
            f"('{_id(1)}', '{_id(11)}', 3, 'with document'), "
            f"('{_id(2)}', NULL, NULL, 'without'), "
            f"('{_id(3)}', '{_id(12)}', NULL, 'document only')"
        )
    )


def test_revision_chain_and_model_parity() -> None:
    migration = _migration()
    assert (migration.revision, migration.down_revision) == ("20261216_0003", "20261216_0002")
    assert set(migration.COLUMN_NAMES) <= set(EvaluationQuestion.__table__.columns.keys())


def test_every_identifier_fits_the_postgresql_limit() -> None:
    migration = _migration()
    names = {name for name, _condition in migration.CHECKS}
    model_names = {
        str(c.name)
        for c in EvaluationQuestion.__table__.constraints
        if isinstance(c, sa.CheckConstraint) and c.name
    }
    assert names == model_names
    assert [name for name in names if len(name) > 63] == []


def test_sqlite_upgrade_backfills_sources_and_downgrade_restores_the_old_shape(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    migration = _migration()
    monkeypatch.setattr(migration, "BACKFILL_BATCH", 1)  # several batches
    engine = sa.create_engine("sqlite:///:memory:")
    with engine.begin() as connection:
        _legacy(connection)
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
            columns = {
                c["name"] for c in sa.inspect(connection).get_columns("evaluation_questions")
            }
            assert set(migration.COLUMN_NAMES) <= columns
            rows = {
                row.question: row
                for row in connection.execute(
                    sa.text("SELECT question, expected_sources FROM evaluation_questions")
                )
            }
            sources = json.loads(rows["with document"].expected_sources)
            assert sources == [
                {
                    "document_id": str(__import__("uuid").UUID(_id(11))),
                    "page_number": 3,
                    "chunk_id": None,
                    "document_version_id": None,
                }
            ]
            assert json.loads(rows["document only"].expected_sources)[0]["page_number"] is None
            assert rows["without"].expected_sources is None
            # The CHECKs hold on a table that came through the batch rebuild.
            for bad in ("expected_behavior = 'maybe'", "split = 'val'", "weight = 0"):
                with pytest.raises(sa.exc.IntegrityError):
                    connection.execute(
                        sa.text(f"UPDATE evaluation_questions SET {bad} WHERE id = '{_id(2)}'")
                    )
            connection.execute(
                sa.text(
                    "UPDATE evaluation_questions SET expected_behavior = 'refuse', split = 'dev', "
                    f"weight = 2.5 WHERE id = '{_id(2)}'"
                )
            )
            # A rerun changes nothing (rows already have sources).
            migration._backfill_sources()
            migration.downgrade()
            columns = {
                c["name"] for c in sa.inspect(connection).get_columns("evaluation_questions")
            }
            assert columns.isdisjoint(migration.COLUMN_NAMES)
            kept = connection.execute(
                sa.text(
                    "SELECT expected_document_id, expected_page_number FROM evaluation_questions"
                )
            ).all()
            assert len(kept) == 3 and kept[0][1] == 3
