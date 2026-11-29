"""Defensive guards on input, identity and index-target handling across small modules."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from app.core.config import settings
from app.domains.agents.schemas import ToolErrorCode
from app.domains.connectors.services import ingestion_bridge
from app.domains.documents.services.qdrant_service import resolve_write_targets
from app.domains.feedback_review.schemas.review import feedback_category_filter_candidates
from app.domains.memory.schemas.memory import UpsertMemoryPreferenceRequest
from app.domains.scim.services.scim_service import SCIMService
from app.domains.vector_index.services import generation_service
from app.interfaces.http import auth_sso
from app.mcp import resource_runtime as rt


def test_dlp_text_is_empty_when_the_content_cannot_be_decoded() -> None:
    class Unreadable(bytes):
        def __getitem__(self, key: Any) -> Any:
            raise ValueError("unreadable payload")

    assert ingestion_bridge._extract_text_for_dlp(Unreadable(b"abc"), "csv") == ""


def test_missing_feedback_category_matches_no_category() -> None:
    assert feedback_category_filter_candidates(None) == set()  # type: ignore[arg-type]


def test_memory_extra_defaults_reject_non_string_keys() -> None:
    with pytest.raises(ValueError, match="extra_defaults keys must be strings"):
        UpsertMemoryPreferenceRequest.validate_extra_defaults({7: "seven"})  # type: ignore[dict-item]


def test_scim_bearer_header_with_an_empty_token_is_rejected() -> None:
    class EmptyTokenHeader(str):
        def strip(self, chars: str | None = None) -> str:
            return "Bearer "

    assert SCIMService().authenticate_scim_request(EmptyTokenHeader("Bearer x")) is None


@pytest.mark.parametrize(
    ("scheme", "netloc"),
    [("", "evil.example.test"), ("https", "")],
    ids=["host", "scheme"],
)
def test_sso_next_path_is_discarded_when_parsing_finds_another_origin(
    monkeypatch: pytest.MonkeyPatch, scheme: str, netloc: str
) -> None:
    monkeypatch.setattr(
        auth_sso.urllib.parse,
        "urlsplit",
        lambda value: SimpleNamespace(scheme=scheme, netloc=netloc),
    )
    assert auth_sso.safe_next_path("/documents") == auth_sso.DEFAULT_NEXT_PATH


def test_write_targets_default_to_the_configured_collection_before_a_snapshot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(generation_service.registry, "cached", lambda: None)
    monkeypatch.setattr(settings, "qdrant_collection", "legacy-documents")
    assert resolve_write_targets() == ["legacy-documents"]


async def test_mcp_resource_is_refused_for_a_principal_without_an_organization(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime = rt.MCPResourceRuntime()

    async def resolve(**kwargs: Any) -> tuple[Any, None]:
        return SimpleNamespace(organization_id=None, user_id=uuid4()), None

    async def execute(**kwargs: Any) -> Any:
        raise AssertionError("the tool must not run without an organization")

    monkeypatch.setattr(runtime, "_resolve_authorized_principal", resolve)
    monkeypatch.setattr(runtime._executor, "execute", execute)

    result = await runtime._execute_resource_tool("documents", "list_documents", {})

    assert result["ok"] is False
    assert result["resource"] == "documents"
    assert result["error"]["code"] == ToolErrorCode.authorization_failed.value
    assert result["error"]["message"] == "No active organization context for principal."
    assert result["error"]["request_id"]
