"""Generated table reference in docs/06_DATABASE_SCHEMA.md (1.0.0, R10-06)."""

from __future__ import annotations

import importlib.util
import os
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from unittest import mock

import pytest

import app.models  # noqa: F401  (registers every model on Base.metadata)
from app.db import rls
from app.db.base import Base

REPO = Path(__file__).resolve().parents[2]
DOC = REPO / "docs" / "06_DATABASE_SCHEMA.md"
SCRIPT = REPO / "backend" / "scripts" / "export_schema_doc.py"


@pytest.fixture(autouse=True)
def _restore_environment() -> Iterator[None]:
    # main() without a loader applies the export environment (ENVIRONMENT=development and
    # stubs) to os.environ; restore the test session's values so later tests are unaffected.
    with mock.patch.dict(os.environ):
        yield


def _script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("export_schema_doc_under_test", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_generation_is_deterministic() -> None:
    script = _script()
    assert script.render_block() == script.render_block()


def test_committed_doc_matches_the_models() -> None:
    script = _script()
    current = DOC.read_text(encoding="utf-8")
    assert script.splice(current, script.render_block()) == current, script.REGENERATE_HINT


def test_check_mode_passes_on_committed_doc_and_detects_drift(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    script = _script()
    assert script.main(["--check", "--doc", str(DOC)]) == 0
    drifted = tmp_path / "doc.md"
    text = DOC.read_text(encoding="utf-8")
    drifted.write_text(text.replace("### `users`", "### `users_renamed`", 1), encoding="utf-8")
    assert script.main(["--check", "--doc", str(drifted)]) == 1
    assert "differs from the models" in capsys.readouterr().err
    assert drifted.read_text(encoding="utf-8").count("users_renamed") == 1


def test_write_mode_repairs_drift_and_keeps_prose(tmp_path: Path) -> None:
    script = _script()
    target = tmp_path / "doc.md"
    target.write_text(
        f"before prose\n\n{script.START_MARKER}\nSENTINEL-OLD-TEXT\n{script.END_MARKER}\n\nafter prose\n",
        encoding="utf-8",
    )
    assert script.main(["--doc", str(target)]) == 0
    written = target.read_text(encoding="utf-8")
    assert written.startswith("before prose\n")
    assert written.endswith("after prose\n")
    assert "SENTINEL-OLD-TEXT" not in written
    assert script.main(["--check", "--doc", str(target)]) == 0


def test_missing_markers_exit_two(tmp_path: Path) -> None:
    script = _script()
    target = tmp_path / "doc.md"
    target.write_text("no markers here\n", encoding="utf-8")
    assert script.main(["--doc", str(target)]) == 2
    with pytest.raises(ValueError):
        script.splice("no markers here", "x")


def test_every_table_has_a_section_and_rls_class() -> None:
    script = _script()
    block = script.render_block()
    classes = script.rls_classes()
    for table in Base.metadata.tables.values():
        assert f"### `{table.name}`\n" in block
        expected = classes.get(table.name, "none")
        section = block.split(f"### `{table.name}`\n", 1)[1].split("\n### ", 1)[0]
        assert f"RLS class: `{expected}`" in section
    assert classes["document_chunks"] == "pending"
    assert classes["users"] == "identity"
    assert classes["documents"] == "strict" or classes["documents"] == "lookup"
    assert set(rls.RLS_PENDING_TABLES) <= set(Base.metadata.tables)


def test_section_lists_keys_indexes_and_constraints() -> None:
    script = _script()
    section = script.render_table(Base.metadata.tables["document_chunks"], "pending")
    assert "| Column | Type | Null | Default | PK |" in section
    assert "- Primary key: (id)" in section
    assert "- Foreign keys:" in section
    assert "- Indexes:" in section


def test_header_names_the_alembic_head() -> None:
    script = _script()
    head = script.alembic_head()
    assert head
    assert f"Alembic head: `{head}`" in script.render_block()
