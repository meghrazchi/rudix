"""docs/29 and docs/api/openapi.public.json stay in step with the code (R09-07)."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from app.api import openapi_public
from app.api.openapi_surface import public_operations
from app.core import error_codes
from app.core.config import settings
from app.main import app

REPO = Path(__file__).resolve().parents[2]
DOC_29 = REPO / "docs" / "29_PUBLIC_API_AND_DEPRECATION_POLICY.md"
PUBLIC_JSON = REPO / "docs" / "api" / "openapi.public.json"
SCRIPT = REPO / "backend" / "scripts" / "export_openapi.py"
EXTRA_STRUCTURED_CODES = ("rate_limit_exceeded", "rate_limiter_unavailable", "plan_limit_exceeded")


def _all_error_codes() -> set[str]:
    codes = set(error_codes.DETAIL_ERROR_CODES.values())
    codes |= {code for _, code in error_codes.DETAIL_ERROR_PATTERNS}
    codes |= set(error_codes.STATUS_ERROR_CODES.values())
    for name in dir(error_codes):
        value = getattr(error_codes, name)
        if name.isupper() and isinstance(value, str) and not name.endswith("_MESSAGE"):
            codes.add(value)
    return codes


def _public_document() -> dict[str, Any]:
    return json.loads(PUBLIC_JSON.read_text(encoding="utf-8"))


def _live_public() -> dict[str, Any]:
    operations = public_operations(app.routes, api_prefix=settings.api_prefix)
    return openapi_public.build_public_schema(app.openapi(), operations)


def test_every_error_code_is_documented() -> None:
    text = DOC_29.read_text(encoding="utf-8")
    missing = sorted(code for code in _all_error_codes() if f"`{code}`" not in text)
    assert missing == []
    for code in EXTRA_STRUCTURED_CODES:
        assert f"`{code}`" in text


def test_every_public_operation_is_in_the_generated_document() -> None:
    document = _public_document()
    operations = public_operations(app.routes, api_prefix=settings.api_prefix)
    assert operations
    missing = sorted(
        f"{method.upper()} {path}"
        for method, path in operations
        if method not in document["paths"].get(path, {})
    )
    assert missing == []


def test_generated_document_has_only_public_operations() -> None:
    document = _public_document()
    operations = public_operations(app.routes, api_prefix=settings.api_prefix)
    listed = {
        (method, path)
        for path, item in document["paths"].items()
        for method in item
        if method in openapi_public.HTTP_METHODS
    }
    assert listed == operations
    assert not [path for path in document["paths"] if path.startswith("/api/v1/admin")]
    for internal in ("/api/v1/auth/login", "/api/v1/chat/ws-ticket", "/api/v1/scim/v2/Users"):
        assert internal not in document["paths"]


def test_committed_document_matches_the_app() -> None:
    assert _public_document() == json.loads(json.dumps(_live_public()))


def test_every_public_path_is_named_in_doc_29() -> None:
    text = DOC_29.read_text(encoding="utf-8")
    for path in _public_document()["paths"]:
        stem = path.split("{")[0].rstrip("/")
        assert stem in text, path


def test_document_describes_auth_errors_and_examples() -> None:
    document = _public_document()
    schemes = document["components"]["securitySchemes"]
    assert schemes["ApiKey"]["bearerFormat"] == "rudix_..."
    assert schemes["ServiceAccountToken"]["bearerFormat"] == "svc_..."
    assert document["servers"]
    description = document["info"]["description"]
    for heading in ("## Authentication", "## Pagination", "## Errors", "## Rate limits"):
        assert heading in description
    schemas = document["components"]["schemas"]
    for name in ("ChatQueryRequest", "ChatQueryResponse", "UploadDocumentResponse"):
        assert schemas[name]["examples"], name
    upload = document["paths"]["/api/v1/documents/upload"]["post"]["responses"]
    assert upload["429"] == {"$ref": "#/components/responses/RateLimited"}
    status = document["paths"]["/api/v1/documents/{document_id}/status"]["get"]["responses"]
    assert status["404"] == {"$ref": "#/components/responses/NotFound"}
    assert "404" not in document["paths"]["/api/v1/documents"]["get"]["responses"]
    assert "Retry-After" in document["components"]["responses"]["RateLimited"]["headers"]


def test_error_envelope_detail_alias_is_deprecated_not_removed() -> None:
    # R10-02: `detail` stays for all of /api/v1 (removal only in /api/v2).
    envelope = _public_document()["components"]["schemas"]["ErrorEnvelope"]
    assert envelope["required"] == ["error"]
    assert envelope["properties"]["detail"]["deprecated"] is True
    assert "/api/v2" in envelope["properties"]["detail"]["description"]
    assert "deprecated" not in envelope["properties"]["error"]


def test_prune_components_follows_references() -> None:
    schemas = {
        "A": {"properties": {"b": {"$ref": "#/components/schemas/B"}}},
        "B": {"items": [{"$ref": "#/components/schemas/C"}]},
        "C": {"type": "string"},
        "Unused": {"type": "integer"},
    }
    paths = {"/x": {"get": {"responses": {"200": {"$ref": "#/components/schemas/A"}}}}}
    assert list(openapi_public.prune_components(paths, schemas)) == ["A", "B", "C"]
    dangling = {"/y": {"get": {"$ref": "#/components/schemas/Missing"}}}
    assert openapi_public.prune_components(dangling, schemas) == {}


def test_build_public_schema_keeps_path_parameters_and_drops_other_methods() -> None:
    full = {
        "openapi": "3.1.0",
        "info": {"title": "x", "version": "1"},
        "paths": {
            "/a/{id}": {
                "parameters": [{"name": "id", "in": "path"}],
                "get": {"tags": ["t"], "responses": {}},
                "post": {"tags": ["u"], "responses": {}},
            },
            "/b": {"get": {"responses": {}}},
        },
        "components": {"schemas": {}},
    }
    built = openapi_public.build_public_schema(full, {("get", "/a/{id}")})
    assert list(built["paths"]) == ["/a/{id}"]
    assert set(built["paths"]["/a/{id}"]) == {"parameters", "get"}
    assert built["tags"] == [{"name": "t"}]
    assert built["info"]["title"] == openapi_public.PUBLIC_TITLE
    assert built["info"]["version"] == "1"


def _load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("export_openapi_public_under_test", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_script_public_export_and_check(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    script = _load_script()
    public = {"openapi": "3.1.0", "paths": {"/p": {}}}

    def full_loader() -> dict[str, Any]:
        raise AssertionError("the full schema must not be loaded for --public")

    out = tmp_path / "public.json"
    assert script.main(["--public", str(out)], full_loader, lambda: public) == 0
    assert json.loads(out.read_text()) == public
    assert script.main(["--public", "--check", str(out)], full_loader, lambda: public) == 0
    changed = {"openapi": "3.1.0", "paths": {"/q": {}}}
    assert script.main(["--public", "--check", str(out)], full_loader, lambda: changed) == 1
    assert "--public" in capsys.readouterr().err


def test_script_public_loader_builds_the_document() -> None:
    script = _load_script()
    document = script.load_public_schema()
    assert document["info"]["title"] == openapi_public.PUBLIC_TITLE
    assert "/api/v1/documents/upload" in document["paths"]
