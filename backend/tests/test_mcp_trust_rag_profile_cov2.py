"""Coverage round 2 for MCPTrustService branches and RAG profile service resolution."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from app.domains.mcp.trust_service import AllowlistDenied, MCPTrustService, PayloadTooLarge
from app.domains.rag_profiles.services import rag_profile_service as rps

service = MCPTrustService()


def _policy(**fields: Any) -> Any:
    data: dict[str, Any] = {
        "allowed_tools": None,
        "allowed_resources": None,
        "allowed_prompts": None,
        "allowed_collections": None,
        "allowed_roles": None,
        "redact_document_text": True,
        "max_chunk_chars": None,
        "max_request_bytes": None,
        "max_response_bytes": None,
    }
    data.update(fields)
    return SimpleNamespace(**data)


def test_resource_allowlist_patterns() -> None:
    policy = _policy(allowed_resources=["rudix://documents/*", "rudix://exact"])
    service.check_resource_allowed(policy, "rudix://documents/42")
    service.check_resource_allowed(policy, "rudix://exact")
    with pytest.raises(AllowlistDenied) as exc:
        service.check_resource_allowed(policy, "rudix://other/1")
    assert exc.value.resource_type == "resource"
    assert exc.value.name == "rudix://other/1"
    with pytest.raises(AllowlistDenied):
        service.check_resource_allowed(policy, "rudix://exact/extra")
    service.check_resource_allowed(_policy(), "anything")


def test_other_allowlists_default_open_and_deny_unknown_names() -> None:
    service.check_prompt_allowed(_policy(), "p")
    service.check_collection_allowed(_policy(), "c")
    service.check_role_allowed(_policy(), "viewer")
    service.check_tool_allowed(_policy(), "t")
    with pytest.raises(AllowlistDenied, match="prompt not in allowlist: 'p'"):
        service.check_prompt_allowed(_policy(allowed_prompts=["x"]), "p")
    service.check_prompt_allowed(_policy(allowed_prompts=["p"]), "p")
    with pytest.raises(AllowlistDenied, match="collection"):
        service.check_collection_allowed(_policy(allowed_collections=["x"]), "c")
    service.check_collection_allowed(_policy(allowed_collections=["c"]), "c")
    with pytest.raises(AllowlistDenied, match="role"):
        service.check_role_allowed(_policy(allowed_roles=["admin"]), "viewer")


def test_redaction_and_truncation_matrix() -> None:
    long_text = "x" * 20
    assert (
        service.redact_chunk_text(_policy(), "secret") == "[content redacted by MCP trust policy]"
    )
    assert service.redact_chunk_text(_policy(max_chunk_chars=50), "short") == "short"
    truncated = service.redact_chunk_text(_policy(max_chunk_chars=5), long_text)
    assert truncated == "xxxxx… [truncated by MCP trust policy]"
    open_policy = _policy(redact_document_text=False)
    assert service.redact_chunk_text(open_policy, long_text) == long_text
    assert (
        service.redact_chunk_text(_policy(redact_document_text=False, max_chunk_chars=50), "ok")
        == "ok"
    )
    cut = service.redact_chunk_text(
        _policy(redact_document_text=False, max_chunk_chars=5), long_text
    )
    assert cut.startswith("xxxxx")
    assert cut.endswith("[truncated by MCP trust policy]")


def test_size_limits() -> None:
    service.enforce_request_size(_policy(), 10**9)
    service.enforce_response_size(_policy(), 10**9)
    service.enforce_request_size(_policy(max_request_bytes=10), 10)
    service.enforce_response_size(_policy(max_response_bytes=10), 10)
    with pytest.raises(PayloadTooLarge) as request_exc:
        service.enforce_request_size(_policy(max_request_bytes=10), 11)
    assert (request_exc.value.direction, request_exc.value.size, request_exc.value.limit) == (
        "request",
        11,
        10,
    )
    with pytest.raises(PayloadTooLarge, match="response payload 11 bytes exceeds limit 10"):
        service.enforce_response_size(_policy(max_response_bytes=10), 11)


# ---- rag profile service --------------------------------------------------------------------


class _Repo:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.override: Any = None
        self.profile: Any = None
        self.default_profile: Any = None

    async def clear_default_flag(self, db: Any, **kwargs: Any) -> None:
        self.calls.append(f"clear:{kwargs['exclude_id']}")

    async def update_profile(self, db: Any, profile: Any, **kwargs: Any) -> Any:
        self.calls.append(f"update:bump={kwargs['bump_version']}")
        profile.version += 1 if kwargs["bump_version"] else 0
        return profile

    async def create_version_snapshot(self, db: Any, **kwargs: Any) -> None:
        self.calls.append(f"snapshot:v{kwargs['version_number']}")

    async def get_collection_override(self, db: Any, **_: Any) -> Any:
        return self.override

    async def get_profile(self, db: Any, **_: Any) -> Any:
        return self.profile

    async def get_default_profile(self, db: Any, **_: Any) -> Any:
        return self.default_profile


def _profile(**fields: Any) -> Any:
    data: dict[str, Any] = {
        "id": uuid4(),
        "version": 1,
        "is_default": False,
        "is_archived": False,
        "config": {"top_k": 5},
    }
    data.update(fields)
    return SimpleNamespace(**data)


async def test_update_profile_clears_other_defaults_and_snapshots_config_changes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = _Repo()
    monkeypatch.setattr(rps, "_repo", repo)
    profile = _profile()
    updated = await rps.update_profile_with_version(
        object(),  # type: ignore[arg-type]
        profile,
        name="n",
        description=None,
        config={"top_k": 8},
        set_as_default=True,
        updated_by_id=None,
        change_note="note",
        organization_id=uuid4(),
    )
    assert updated is profile
    assert repo.calls == [f"clear:{profile.id}", "update:bump=True", "snapshot:v2"]

    repo.calls.clear()
    default_profile = _profile(is_default=True)
    await rps.update_profile_with_version(
        object(),  # type: ignore[arg-type]
        default_profile,
        name=None,
        description="d",
        config=None,
        set_as_default=True,
        updated_by_id=None,
        change_note=None,
        organization_id=uuid4(),
    )
    assert repo.calls == ["update:bump=False"]


async def test_rollback_records_a_new_snapshot(monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _Repo()
    monkeypatch.setattr(rps, "_repo", repo)
    profile = _profile()
    version = SimpleNamespace(config_snapshot={"top_k": 3}, version_number=1)
    await rps.rollback_to_version(
        object(),  # type: ignore[arg-type]
        profile,
        version,  # type: ignore[arg-type]
        rolled_back_by_id=None,
        change_note=None,
        organization_id=uuid4(),
    )
    assert repo.calls == ["update:bump=True", "snapshot:v2"]


async def test_resolve_profile_for_context_precedence(monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _Repo()
    monkeypatch.setattr(rps, "RagProfileRepository", lambda: repo)
    org, collection = uuid4(), uuid4()

    async def resolve(collection_id: Any) -> tuple[Any, str]:
        return await rps.resolve_profile_for_context(
            object(),  # type: ignore[arg-type]
            organization_id=org,
            collection_id=collection_id,
        )

    assert await resolve(None) == (None, "system_default")
    assert await resolve(collection) == (None, "system_default")

    repo.default_profile = _profile()
    assert await resolve(collection) == (repo.default_profile, "org_default")

    repo.override = SimpleNamespace(rag_profile_id=uuid4())
    repo.profile = _profile(is_archived=True)
    assert await resolve(collection) == (repo.default_profile, "org_default")
    repo.profile = None
    assert await resolve(collection) == (repo.default_profile, "org_default")
    repo.profile = _profile()
    assert await resolve(collection) == (repo.profile, "collection_override")
    assert await resolve(None) == (repo.default_profile, "org_default")
