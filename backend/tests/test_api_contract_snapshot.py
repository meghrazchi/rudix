"""The live public API keeps the 1.0 contract (R10-01).

``make test`` runs this, so a breaking change to a public operation fails locally as well
as in the "API breaking-change check" CI job. Additive changes pass. Fix a failure by making
the change additive (docs/29, "The 1.0 contract"); never by editing the baseline.
"""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
from types import ModuleType
from unittest import mock

from app.api.contract_compat import breaking, compare

REPO = Path(__file__).resolve().parents[2]
BASELINE = REPO / "docs" / "api" / "contract" / "openapi.public.v1.json"
EXPORT_SCRIPT = REPO / "backend" / "scripts" / "export_openapi.py"


def _export_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("export_openapi_for_contract", EXPORT_SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_live_public_export_has_no_breaking_change_against_the_baseline() -> None:
    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
    # The export forces its own environment (ENVIRONMENT=development, stubs); restore the
    # test session's pins afterwards so later tests are not affected.
    with mock.patch.dict(os.environ):
        live = json.loads(json.dumps(_export_script().load_public_schema()))
    found = breaking(compare(baseline, live))
    assert [f"{f.rule} {f.pointer}" for f in found] == []


def test_baseline_is_a_public_document() -> None:
    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
    assert baseline["openapi"].startswith("3.1")
    assert baseline["paths"]
    assert not [path for path in baseline["paths"] if path.startswith("/api/v1/admin")]
