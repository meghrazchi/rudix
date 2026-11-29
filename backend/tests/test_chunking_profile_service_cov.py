"""Coverage round 2: ChunkingProfileService guards, default switching and target resolution."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException

from app.domains.admin.schemas.chunking_profiles import (
    ChunkingProfileConfigInput,
    ChunkingProfilePreviewRequest,
    ChunkingProfileUpdateRequest,
)
from app.domains.admin.services.chunking_profile_service import ChunkingProfileService

ORG = uuid4()
USER = uuid4()
CONFIG = {"strategy": "token_recursive", "chunk_size_tokens": 300, "chunk_overlap_tokens": 30}


def _profile(**kw: Any) -> Any:
    base: dict[str, Any] = {
        "id": uuid4(),
        "organization_id": ORG,
        "name": "P",
        "slug": "p",
        "config_json": dict(CONFIG),
        "is_default": False,
        "is_system": False,
        "created_at": datetime.now(UTC),
        "updated_at": datetime.now(UTC),
        "created_by_user_id": None,
        "updated_by_user_id": None,
    }
    base.update(kw)
    return SimpleNamespace(**base)


class _Repo:
    def __init__(self, profile: Any = None) -> None:
        self.profile = profile
        self.cleared: list[dict[str, Any]] = []
        self.updates: list[dict[str, Any]] = []
        self.deleted: list[Any] = []

    async def get_by_id(self, session: Any, *, profile_id: UUID, organization_id: UUID) -> Any:
        return self.profile

    async def clear_org_default(self, session: Any, **kwargs: Any) -> None:
        self.cleared.append(kwargs)

    async def update(self, session: Any, *, profile: Any, **kwargs: Any) -> Any:
        self.updates.append(kwargs)
        for key, value in kwargs.items():
            if value is not None and hasattr(profile, key):
                setattr(profile, key, value)
        if kwargs.get("is_default") is not None:
            profile.is_default = kwargs["is_default"]
        return profile

    async def delete(self, session: Any, *, profile: Any) -> None:
        self.deleted.append(profile)


def _service(profile: Any = None) -> tuple[ChunkingProfileService, _Repo]:
    repo = _Repo(profile)
    return ChunkingProfileService(repository=repo), repo  # type: ignore[arg-type]


async def _status(coro: Any) -> tuple[int, str]:
    with pytest.raises(HTTPException) as info:
        await coro
    return info.value.status_code, str(info.value.detail)


@pytest.mark.asyncio
async def test_update_profile_guards_and_default_switching() -> None:
    session = object()
    missing, _ = _service(None)
    update = ChunkingProfileUpdateRequest(name="New")
    code, detail = await _status(
        missing.update_profile(
            session,
            profile_id=uuid4(),
            organization_id=ORG,
            updated_by_user_id=USER,
            payload=update,  # type: ignore[arg-type]
        )
    )
    assert (code, detail) == (404, "Chunking profile not found")

    system, _ = _service(_profile(is_system=True))
    code, detail = await _status(
        system.update_profile(
            session,
            profile_id=uuid4(),
            organization_id=ORG,
            updated_by_user_id=USER,
            payload=update,  # type: ignore[arg-type]
        )
    )
    assert (code, detail) == (403, "System profiles cannot be modified")

    promote, repo = _service(_profile())
    result = await promote.update_profile(
        session,  # type: ignore[arg-type]
        profile_id=uuid4(),
        organization_id=ORG,
        updated_by_user_id=USER,
        payload=ChunkingProfileUpdateRequest(set_as_default=True),
    )
    assert result.is_default is True
    assert repo.cleared[0]["organization_id"] == ORG
    assert repo.updates[0]["is_default"] is True

    demote, repo = _service(_profile(is_default=True))
    result = await demote.update_profile(
        session,  # type: ignore[arg-type]
        profile_id=uuid4(),
        organization_id=ORG,
        updated_by_user_id=USER,
        payload=ChunkingProfileUpdateRequest(set_as_default=False),
    )
    assert result.is_default is False and repo.cleared == []


@pytest.mark.asyncio
async def test_delete_profile_guards() -> None:
    session = object()
    missing, _ = _service(None)
    assert (
        await _status(missing.delete_profile(session, profile_id=uuid4(), organization_id=ORG))
    )[  # type: ignore[arg-type]
        0
    ] == 404
    system, repo = _service(_profile(is_system=True))
    code, detail = await _status(
        system.delete_profile(session, profile_id=uuid4(), organization_id=ORG)  # type: ignore[arg-type]
    )
    assert (code, detail) == (403, "System profiles cannot be deleted")
    assert repo.deleted == []
    normal, repo = _service(_profile())
    await normal.delete_profile(session, profile_id=uuid4(), organization_id=ORG)  # type: ignore[arg-type]
    assert len(repo.deleted) == 1


@pytest.mark.asyncio
async def test_set_default_paths() -> None:
    session = object()
    missing, _ = _service(None)
    code, _ = await _status(
        missing.set_default(
            session,
            profile_id=uuid4(),
            organization_id=ORG,
            updated_by_user_id=USER,  # type: ignore[arg-type]
        )
    )
    assert code == 404
    already, repo = _service(_profile(is_default=True))
    result = await already.set_default(
        session,
        profile_id=uuid4(),
        organization_id=ORG,
        updated_by_user_id=USER,  # type: ignore[arg-type]
    )
    assert result.is_default is True and repo.cleared == [] and repo.updates == []
    other, repo = _service(_profile())
    result = await other.set_default(
        session,
        profile_id=uuid4(),
        organization_id=ORG,
        updated_by_user_id=USER,  # type: ignore[arg-type]
    )
    assert result.is_default is True and len(repo.cleared) == 1


@pytest.mark.asyncio
async def test_preview_warns_about_tiny_chunks_and_handles_empty_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, _ = _service()
    config = ChunkingProfileConfigInput(**CONFIG)
    short = await service.preview(ChunkingProfilePreviewRequest(config=config, sample_text="Hi."))
    assert short.chunk_count >= 1
    assert any("fewer than 20 tokens" in w for w in short.warnings)

    class _Strategy:
        async def chunk(self, **kwargs: Any) -> list[Any]:
            return []

    class _Registry:
        def resolve(self, *a: Any, **k: Any) -> _Strategy:
            return _Strategy()

    from app.domains.documents.chunking import registry

    monkeypatch.setattr(registry, "get_registry", lambda: _Registry())
    empty = await service.preview(
        ChunkingProfilePreviewRequest(config=config, sample_text="anything")
    )
    assert empty.chunk_count == 0 and empty.sample_chunks == []
    assert empty.warnings == ["No chunks produced — sample text may be too short."]


@pytest.mark.asyncio
async def test_resolve_profile_config_for_reindex() -> None:
    session = object()
    service, _ = _service(_profile())
    assert (
        await service.resolve_profile_config_for_reindex(
            session,
            profile_id=None,
            inline_config=None,
            organization_id=ORG,  # type: ignore[arg-type]
        )
        is None
    )
    inline = ChunkingProfileConfigInput(**CONFIG)
    resolved = await service.resolve_profile_config_for_reindex(
        session,
        profile_id="x",
        inline_config=inline,
        organization_id=ORG,  # type: ignore[arg-type]
    )
    assert resolved is not None and resolved["chunk_size_tokens"] == 300
    code, detail = await _status(
        service.resolve_profile_config_for_reindex(
            session,
            profile_id="not-a-uuid",
            inline_config=None,
            organization_id=ORG,  # type: ignore[arg-type]
        )
    )
    assert (code, detail) == (422, "chunking_profile_id must be a valid UUID")
    missing, _ = _service(None)
    pid = str(uuid4())
    code, detail = await _status(
        missing.resolve_profile_config_for_reindex(
            session,
            profile_id=pid,
            inline_config=None,
            organization_id=ORG,  # type: ignore[arg-type]
        )
    )
    assert code == 404 and pid in detail
    assert await service.resolve_profile_config_for_reindex(
        session,
        profile_id=pid,
        inline_config=None,
        organization_id=ORG,  # type: ignore[arg-type]
    ) == dict(CONFIG)


@pytest.mark.asyncio
async def test_resolve_profile_target_for_evaluation() -> None:
    session = object()
    profile = _profile(name="Named")
    service, _ = _service(profile)
    code, detail = await _status(
        service.resolve_profile_target_for_evaluation(
            session,
            profile_id=None,
            inline_config=None,
            organization_id=ORG,  # type: ignore[arg-type]
        )
    )
    assert code == 422 and "requires profile_id or inline_config" in detail

    inline = await service.resolve_profile_target_for_evaluation(
        session,  # type: ignore[arg-type]
        profile_id=None,
        inline_config=ChunkingProfileConfigInput(**CONFIG),
        organization_id=ORG,
    )
    assert inline["profile_source"] == "inline_profile"
    assert inline["label"] == "Inline token_recursive" and inline["chunking_profile_id"] is None
    assert inline["profile_version"].startswith("cfg-")

    code, detail = await _status(
        service.resolve_profile_target_for_evaluation(
            session,
            profile_id="bad",
            inline_config=None,
            organization_id=ORG,  # type: ignore[arg-type]
        )
    )
    assert (code, detail) == (422, "chunking_profile_id must be a valid UUID")

    stored = await service.resolve_profile_target_for_evaluation(
        session,
        profile_id=str(profile.id),
        inline_config=None,
        organization_id=ORG,  # type: ignore[arg-type]
    )
    assert stored["profile_source"] == "organization_profile"
    assert stored["label"] == "Named" and stored["chunking_profile_id"] == str(profile.id)
    assert stored["profile_version"] == service._profile_version_for_config(CONFIG)

    missing, _ = _service(None)
    code, detail = await _status(
        missing.resolve_profile_target_for_evaluation(
            session,
            profile_id=str(uuid4()),
            inline_config=None,
            organization_id=ORG,  # type: ignore[arg-type]
        )
    )
    assert code == 404 and "not found" in detail
