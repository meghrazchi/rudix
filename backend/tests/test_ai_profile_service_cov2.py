"""Profile service: env defaults, deletion, resolution and validation guards."""

from __future__ import annotations

from uuid import UUID

import pytest
import pytest_asyncio
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.ai.profile import service
from app.domains.ai.profile.schemas import (
    TaskType,
    UpsertModelProfileRequest,
    ValidateProfileRequest,
)
from app.models import Organization


@pytest_asyncio.fixture
async def org_id(db_session: AsyncSession) -> UUID:
    organization = Organization(name="prof-cov", slug="prof-cov")
    db_session.add(organization)
    await db_session.flush()
    return organization.id


def _issues(**overrides: object) -> dict[str, str]:
    data: dict[str, object] = {
        "task_type": TaskType.chat,
        "provider_type": "openai",
        "base_model": "gpt-x",
    }
    data.update(overrides)
    response = service.validate_profile(ValidateProfileRequest.model_validate(data))
    return {issue.code: issue.field for issue in response.issues}


def test_embedding_env_default_prefers_the_local_model(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "embedding_default_provider", "local")
    monkeypatch.setattr(settings, "local_embedding_model", "bge-local")
    resolved = service._env_default_for_task(TaskType.embeddings)
    assert (resolved.provider_type, resolved.base_model) == ("local", "bge-local")

    monkeypatch.setattr(settings, "local_embedding_model", "")
    monkeypatch.setattr(settings, "openai_embedding_model", "text-embedding-x")
    fallback = service._env_default_for_task(TaskType.embeddings)
    assert fallback.base_model == "text-embedding-x"


async def _upsert(db: AsyncSession, org: UUID, **overrides: object) -> None:
    kwargs: dict[str, object] = {
        "organization_id": org,
        "task_type": TaskType.chat,
        "profile_name": "Org chat",
        "provider_type": "openai",
        "base_model": "gpt-org",
        "context_window": None,
        "max_tokens": 512,
        "temperature": 0.2,
        "json_mode": False,
        "streaming": True,
        "fallback_provider_key": None,
        "is_experimental": False,
        "cost_metadata": {},
        "updated_by_id": None,
        "change_note": None,
    }
    kwargs.update(overrides)
    await service.upsert_profile(db, **kwargs)  # type: ignore[arg-type]


async def test_resolve_prefers_org_profile_and_delete_reverts_to_env(
    db_session: AsyncSession, org_id: UUID
) -> None:
    await _upsert(db_session, org_id)
    resolved = await service.resolve_task_profile(
        db_session, organization_id=org_id, task_type=TaskType.chat
    )
    assert resolved.base_model == "gpt-org"
    assert resolved.source.value != "env_default"

    assert (
        await service.delete_profile(
            db_session,
            organization_id=org_id,
            task_type=TaskType.chat,
            deleted_by_id=None,
            change_note=None,
        )
        is True
    )
    await db_session.flush()
    reverted = await service.resolve_task_profile(
        db_session, organization_id=org_id, task_type=TaskType.chat
    )
    assert reverted.source.value == "env_default"
    assert reverted.version == 0


async def test_delete_profile_without_a_profile_is_false(
    db_session: AsyncSession, org_id: UUID
) -> None:
    assert (
        await service.delete_profile(
            db_session,
            organization_id=org_id,
            task_type=TaskType.summarization,
            deleted_by_id=None,
            change_note="n/a",
        )
        is False
    )


def test_validation_flags_disabled_local_and_fallback_features(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "feature_enable_local_embedding_profiles", False)
    monkeypatch.setattr(settings, "feature_enable_local_llm_profiles", False)
    monkeypatch.setattr(settings, "feature_enable_provider_fallback", False)
    monkeypatch.setattr(settings, "feature_enable_experimental_profiles", False)

    assert _issues(task_type=TaskType.embeddings, provider_type="local") == {
        "local_embeddings_disabled": "provider_type"
    }
    assert _issues(provider_type="local") == {"local_llm_disabled": "provider_type"}
    assert _issues(fallback_provider_key="anthropic") == {
        "fallback_disabled": "fallback_provider_key"
    }
    assert _issues(task_type=TaskType.embeddings, json_mode=True) == {
        "json_mode_invalid_for_embeddings": "json_mode"
    }
    assert _issues(task_type=TaskType.evaluations) == {"json_mode_required": "json_mode"}
    assert _issues(is_experimental=True) == {
        "experimental_task_type_restricted": "is_experimental",
        "experimental_profiles_disabled": "is_experimental",
    }

    monkeypatch.setattr(settings, "feature_enable_local_embedding_profiles", True)
    monkeypatch.setattr(settings, "feature_enable_provider_fallback", True)
    assert _issues(task_type=TaskType.embeddings, provider_type="local") == {}
    assert _issues(fallback_provider_key="anthropic") == {}


def _upsert_request(**overrides: object) -> UpsertModelProfileRequest:
    data: dict[str, object] = {
        "profile_name": "p",
        "provider_type": " OpenAI ",
        "base_model": " gpt-x ",
    }
    data.update(overrides)
    return UpsertModelProfileRequest.model_validate(data)


def test_upsert_request_normalises_and_validates() -> None:
    request = _upsert_request(fallback_provider_key=" Anthropic ")
    assert (request.provider_type, request.base_model) == ("openai", "gpt-x")
    assert request.fallback_provider_key == "anthropic"
    assert _upsert_request().fallback_provider_key is None
    # An explicit None runs the validator (defaults are not validated) and stays None.
    assert _upsert_request(fallback_provider_key=None).fallback_provider_key is None

    with pytest.raises(ValidationError, match="provider_type must not be blank"):
        _upsert_request(provider_type="   ")
    with pytest.raises(ValidationError, match="base_model must not be blank"):
        _upsert_request(base_model="   ")
    with pytest.raises(ValidationError, match="fallback_provider_key must not be blank"):
        _upsert_request(fallback_provider_key="  ")
    with pytest.raises(ValidationError, match="must differ from provider_type"):
        _upsert_request(fallback_provider_key="OPENAI")
