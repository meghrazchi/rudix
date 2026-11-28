"""Generated route index ``docs/api/ROUTE_INDEX.md`` (1.0.0, R10-01)."""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path
from types import ModuleType
from unittest import mock

import pytest
from fastapi import APIRouter, FastAPI

from app.api import openapi_surface as surface
from app.api import route_index
from app.core.config import settings
from app.main import app

REPO = Path(__file__).resolve().parents[2]
INDEX = REPO / "docs" / "api" / "ROUTE_INDEX.md"
SCRIPT = REPO / "backend" / "scripts" / "export_route_index.py"


def _script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("export_route_index_under_test", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _live() -> str:
    return route_index.render(route_index.build_rows(app.routes, api_prefix=settings.api_prefix))


def test_generation_is_deterministic() -> None:
    assert _live() == _live()
    reversed_rows = list(reversed(route_index.build_rows(app.routes, api_prefix="/api/v1")))
    assert route_index.render(sorted(reversed_rows)) == _live()


def test_committed_index_matches_the_app() -> None:
    assert INDEX.read_text(encoding="utf-8") == _live(), route_index.REGENERATE_COMMAND


def test_every_route_is_classified_and_listed() -> None:
    rows = route_index.build_rows(app.routes, api_prefix=settings.api_prefix)
    assert [row for row in rows if row.audience == route_index.UNCLASSIFIED] == []
    listed = {(row.method, row.path) for row in rows}
    for info in surface.iter_routes(app.routes):
        if info.method != "HEAD":
            assert (info.method, info.path) in listed
    assert all(row.method != "HEAD" for row in rows)
    public = {(row.method.lower(), row.path) for row in rows if row.audience == "public"}
    assert public == surface.public_operations(app.routes, api_prefix=settings.api_prefix)
    deprecated = {(row.method, row.path) for row in rows if row.deprecated}
    assert ("POST", "/api/v1/documents/upload-url") in deprecated


def test_render_marks_unclassified_deprecated_and_untagged_routes() -> None:
    probe = FastAPI()
    router = APIRouter()

    @router.get("/x|y", deprecated=True)
    async def old() -> None:
        return None

    @router.post("/plain", tags=["no-such-tag"])
    async def plain() -> None:
        return None

    probe.include_router(router, prefix="/api/v1")
    rows = route_index.build_rows(probe.routes, api_prefix="/api/v1")
    by_path = {row.path: row for row in rows}
    assert by_path["/api/v1/x|y"].deprecated is True
    assert by_path["/api/v1/plain"].audience == route_index.UNCLASSIFIED
    rendered = route_index.render(rows)
    assert "| GET | `/api/v1/x\\|y` | unclassified | - | yes |" in rendered
    assert "| POST | `/api/v1/plain` | unclassified | no-such-tag |  |" in rendered


def test_check_detects_drift(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    script = _script()
    target = tmp_path / "ROUTE_INDEX.md"

    def loader() -> str:
        return "# index\n"

    assert script.main(["--check", "--output", str(target)], loader=loader) == 1
    assert "Regenerate it" in capsys.readouterr().err
    assert script.main(["--output", str(target)], loader=loader) == 0
    assert target.read_text(encoding="utf-8") == "# index\n"
    assert script.main(["--check", "--output", str(target)], loader=loader) == 0
    target.write_text("# stale\n", encoding="utf-8")
    assert script.main(["--check", "--output", str(target)], loader=loader) == 1
    assert "export_route_index.py" in capsys.readouterr().err


def test_script_loader_renders_the_live_app() -> None:
    # The loader sets the export environment; keep it out of the rest of the session.
    with mock.patch.dict(os.environ):
        assert _script().load_index() == INDEX.read_text(encoding="utf-8")
