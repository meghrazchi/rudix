"""Coverage round 2: prompt template repository lookups by id and active version."""

from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.prompt_templates.repositories.prompt_templates import PromptTemplateRepository
from app.models.organization import Organization


async def _org(db: AsyncSession) -> Organization:
    org = Organization(name="PT", slug=f"pt-{uuid4().hex[:8]}")
    db.add(org)
    await db.flush()
    return org


@pytest.mark.asyncio
async def test_lookup_by_id_is_organization_scoped_and_active_version_follows_counter(
    db_session: AsyncSession,
) -> None:
    repo = PromptTemplateRepository()
    org, other = await _org(db_session), await _org(db_session)
    template = await repo.create_template(
        db_session,
        organization_id=org.id,
        template_key="greeting",
        name="Greeting",
        description=None,
        category="chat",
        created_by_id=None,
    )

    found = await repo.get_template_by_id(
        db_session, organization_id=org.id, prompt_template_id=template.id
    )
    assert found is not None and found.id == template.id
    assert (
        await repo.get_template_by_id(
            db_session, organization_id=other.id, prompt_template_id=template.id
        )
        is None
    )

    # No version is active yet.
    assert await repo.get_active_version(db_session, template=template) is None

    version = await repo.create_version(
        db_session,
        prompt_template_id=template.id,
        version_number=1,
        state="published",
        content="Hello {{name}}",
        variables=[],
        variable_schema={},
        preview_context={},
        change_note=None,
        source_version_number=None,
        created_by_id=None,
    )
    assert version.published_at is not None  # defaulted for published versions
    by_id = await repo.get_version_by_id(db_session, version_id=version.id)
    assert by_id is not None and by_id.content == "Hello {{name}}"
    assert await repo.get_version_by_id(db_session, version_id=uuid4()) is None

    await repo.update_template_version_counters(
        db_session, template=template, active_version_number=1
    )
    active = await repo.get_active_version(db_session, template=template)
    assert active is not None and active.id == version.id
