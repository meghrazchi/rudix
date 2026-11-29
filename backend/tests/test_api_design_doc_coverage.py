"""Every public operation is documented in docs/07 and docs/29 (1.0.0, R10-01).

docs/07 names operations relative to the API prefix (``GET /documents``), docs/29 with it
(``GET /api/v1/documents``). Both are checked as ``METHOD path``, so a new public operation
cannot ship without its design and integrator notes, and the contract review in docs/07
covers the same set.
"""

from __future__ import annotations

import re
from pathlib import Path

from app.api.openapi_surface import AUDIENCE_BY_ROUTE, public_operations, relative_path
from app.core.config import settings
from app.main import app

REPO = Path(__file__).resolve().parents[2]
DOC_07 = REPO / "docs" / "07_API_DESIGN.md"
DOC_29 = REPO / "docs" / "29_PUBLIC_API_AND_DEPRECATION_POLICY.md"
REVIEW_HEADING = "## API contract review (1.0.0)"


def _public() -> list[tuple[str, str]]:
    operations = public_operations(app.routes, api_prefix=settings.api_prefix)
    return sorted((method.upper(), path) for method, path in operations)


def _mentions(text: str, method: str, path: str) -> bool:
    # ``GET /a, GET /b``, ``GET /a`` and ``GET /b`` and table cells all count; the path must
    # end there (``/collections`` does not match inside ``/collections/{collection_id}``).
    pattern = rf"`{method} {re.escape(path)}`|{method} {re.escape(path)}(?![\w/{{])"
    return re.search(pattern, text) is not None


def _review_section() -> str:
    text = DOC_07.read_text(encoding="utf-8")
    start = text.index(REVIEW_HEADING)
    end = text.index("\n## ", start + len(REVIEW_HEADING))
    return text[start:end]


def test_public_set_is_the_frozen_twenty_one() -> None:
    explicit = sorted(key for key, audience in AUDIENCE_BY_ROUTE.items() if audience == "public")
    assert len(explicit) == 21
    assert len(_public()) == 21


def test_every_public_operation_is_in_doc_07() -> None:
    text = DOC_07.read_text(encoding="utf-8")
    missing = []
    for method, path in _public():
        relative = relative_path(path, settings.api_prefix)
        assert relative is not None
        if not _mentions(text, method, relative):
            missing.append(f"{method} {relative}")
    assert missing == [], "Document these operations in docs/07_API_DESIGN.md"


def test_every_public_operation_is_in_the_contract_review() -> None:
    section = _review_section()
    missing = []
    for method, path in _public():
        relative = relative_path(path, settings.api_prefix)
        assert relative is not None
        # The review table groups operations of one path: ``GET /a``, ``PATCH /a``.
        if not _mentions(section, method, relative):
            missing.append(f"{method} {relative}")
    assert missing == [], "Add these operations to the API contract review in docs/07"


def test_every_public_operation_is_in_doc_29() -> None:
    text = DOC_29.read_text(encoding="utf-8")
    missing = [f"{m} {p}" for m, p in _public() if not _mentions(text, m, p)]
    assert missing == [], "Document these operations in docs/29 (What is public)"


def test_mentions_requires_the_whole_path() -> None:
    assert _mentions("see `GET /collections` here", "GET", "/collections")
    assert _mentions("| GET /collections | 200 |", "GET", "/collections")
    assert not _mentions("`GET /collections/{collection_id}`", "GET", "/collections")
    assert not _mentions("`POST /collections`", "GET", "/collections")
