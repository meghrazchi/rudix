"""Error branches and helpers of ``PromptTemplateService``."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from uuid import UUID

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.prompt_templates.repositories.prompt_templates import PromptTemplateRepository
from app.domains.prompt_templates.services.prompt_template_service import PromptTemplateService
from app.domains.prompt_templates.services.rendering import PromptTemplateValidationError
from app.models import Organization
from app.models.enums import PromptTemplateKey, PromptTemplateVersionState

service = PromptTemplateService()
repository = PromptTemplateRepository()


@pytest_asyncio.fixture
async def org_id(db_session: AsyncSession) -> UUID:
    organization = Organization(name="pt-cov", slug="pt-cov")
    db_session.add(organization)
    await db_session.flush()
    return organization.id


async def test_resolve_active_version_error_paths(db_session: AsyncSession, org_id: UUID) -> None:
    with pytest.raises(PromptTemplateValidationError, match="Prompt template not found"):
        await service.resolve_active_version(
            db_session, organization_id=org_id, template_key="does_not_exist"
        )

    templates = await service.ensure_default_templates(db_session, organization_id=org_id)
    template = templates[0]
    version = await service.resolve_active_version(
        db_session, organization_id=org_id, template_key=template.template_key
    )
    assert version.state == PromptTemplateVersionState.published.value

    version.state = PromptTemplateVersionState.draft.value
    await db_session.flush()
    with pytest.raises(PromptTemplateValidationError, match="no published version"):
        await service.resolve_active_version(
            db_session, organization_id=org_id, template_key=template.template_key
        )

    template.active_version_number = None
    await db_session.flush()
    with pytest.raises(PromptTemplateValidationError, match="no published version"):
        await service.resolve_active_version(
            db_session, organization_id=org_id, template_key=template.template_key
        )


async def test_create_draft_needs_a_source_version(db_session: AsyncSession, org_id: UUID) -> None:
    template = await repository.create_template(
        db_session,
        organization_id=org_id,
        template_key="custom_key",
        name="Custom",
        description=None,
        category="custom",
        created_by_id=None,
    )
    with pytest.raises(PromptTemplateValidationError, match="without a source version"):
        await service.create_draft(
            db_session, template=template, source=None, created_by_id=None, change_note=None
        )


async def test_update_version_builds_schema_when_none_is_stored(
    db_session: AsyncSession, org_id: UUID
) -> None:
    template = await repository.create_template(
        db_session,
        organization_id=org_id,
        template_key="custom_key",
        name="Custom",
        description=None,
        category="custom",
        created_by_id=None,
    )
    draft = await repository.create_version(
        db_session,
        prompt_template_id=template.id,
        version_number=1,
        state=PromptTemplateVersionState.draft.value,
        content="Hi {{ who }}",
        variables=[{"name": "who", "required": True}],
        variable_schema={},
        preview_context={"who": "there"},
        change_note=None,
        source_version_number=None,
        created_by_id=None,
    )
    updated = await service.update_mutable_version(
        db_session,
        version=draft,
        content="Hello {{ who }}",
        variables=None,
        variable_schema=None,
        preview_context=None,
        change_note="reword",
    )
    assert updated.content == "Hello {{ who }}"
    assert updated.variable_schema_json == {
        "type": "object",
        "properties": {"who": {"type": "string"}},
        "additionalProperties": False,
        "required": ["who"],
    }

    updated.state = PromptTemplateVersionState.published.value
    with pytest.raises(PromptTemplateValidationError, match="cannot be edited"):
        await service.update_mutable_version(
            db_session,
            version=updated,
            content="x",
            variables=None,
            variable_schema=None,
            preview_context=None,
            change_note=None,
        )


def _version(**fields: Any) -> Any:
    return SimpleNamespace(
        content=fields.get("content", "{{a}}/{{b}}/{{c}}"),
        variables_json=fields.get("variables"),
        preview_context_json=fields.get("preview"),
    )


def test_render_version_layers_preview_defaults_and_overrides() -> None:
    version = _version(
        variables=[
            {"name": "a", "default": "default-a"},
            {"name": "b", "default": "default-b"},
            {"name": "c", "default": None},
            {"name": "", "default": "ignored"},
        ],
        preview={"b": "preview-b"},
    )
    rendered = service.render_version(version=version, context={"c": "ctx-c"})
    assert rendered == "default-a/preview-b/ctx-c"

    with pytest.raises(PromptTemplateValidationError, match="Missing template variables: c"):
        service.render_version(version=version)

    bare = _version(content="plain", variables=None, preview=None)
    assert service.render_version(version=bare) == "plain"


def test_default_definition_for_key() -> None:
    key = next(iter(PromptTemplateKey)).value
    definition = service.default_definition_for_key(key)
    assert definition is not None and definition.key.value == key
    assert service.default_definition_for_key("unknown") is None
