from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import select

import tests.cov_http_helpers  # noqa: F401  (sets required env before app imports)
from app.domains.prompt_templates.services.rendering import PromptTemplateValidationError
from app.interfaces.http import prompt_templates as prompt_http
from app.models.enums import OrganizationRole
from app.models.prompt_template import PromptTemplate, PromptTemplateVersion
from tests import test_prompt_templates_f151 as base

prompt_client = base.prompt_client
_api = base._api
KEY = "answer_generation"


async def _admin(db):
    _user, org, token = await base._seed_principal(db, role=OrganizationRole.admin, prefix="ptcov2")
    return org, base._headers(token=token, organization_id=str(org.id))


async def _template(db, org) -> PromptTemplate:
    return (
        await db.execute(
            select(PromptTemplate).where(
                PromptTemplate.organization_id == org.id, PromptTemplate.template_key == KEY
            )
        )
    ).scalar_one()


@pytest.mark.asyncio
async def test_template_vanishing_after_default_seeding_is_404(
    prompt_client, db_session, monkeypatch
):
    _, h = await _admin(db_session)

    async def nothing(*_a: Any, **_k: Any) -> None:
        return None

    monkeypatch.setattr(prompt_http._repository, "get_template_by_key", nothing)
    resp = await prompt_client.get(_api(f"/prompt-templates/{KEY}"), headers=h)
    assert resp.status_code == 404
    assert resp.json()["detail"] == "Prompt template not found"


@pytest.mark.asyncio
async def test_draft_validation_error_is_a_409_with_the_validation_message(
    prompt_client, db_session, monkeypatch
):
    _, h = await _admin(db_session)

    async def invalid(*_a: Any, **_k: Any) -> None:
        raise PromptTemplateValidationError("draft is not valid: undeclared_variable")

    monkeypatch.setattr(prompt_http._service, "create_draft", invalid)
    resp = await prompt_client.post(_api(f"/prompt-templates/{KEY}/drafts"), json={}, headers=h)
    assert resp.status_code == 409
    assert resp.json()["detail"] == "draft is not valid: undeclared_variable"


@pytest.mark.asyncio
async def test_preview_without_active_version_is_404(prompt_client, db_session):
    org, h = await _admin(db_session)
    await prompt_client.get(_api(f"/prompt-templates/{KEY}"), headers=h)  # seeds defaults
    template = await _template(db_session, org)
    template.active_version_number = None
    await db_session.commit()

    resp = await prompt_client.post(_api(f"/prompt-templates/{KEY}/preview"), json={}, headers=h)
    assert resp.status_code == 404
    assert resp.json()["detail"] == "Prompt template version not found"


@pytest.mark.asyncio
async def test_preview_derives_schema_from_variables_when_none_is_stored(prompt_client, db_session):
    org, h = await _admin(db_session)
    await prompt_client.get(_api(f"/prompt-templates/{KEY}"), headers=h)  # seeds defaults
    template = await _template(db_session, org)
    version = (
        await db_session.execute(
            select(PromptTemplateVersion).where(
                PromptTemplateVersion.prompt_template_id == template.id,
                PromptTemplateVersion.version_number == template.active_version_number,
            )
        )
    ).scalar_one()
    version.variable_schema_json = {}
    await db_session.commit()

    resp = await prompt_client.post(
        _api(f"/prompt-templates/{KEY}/preview"),
        json={
            "content": "Hello {{ who }}",
            "variables": [{"name": "who", "required": True}],
            "context": {"who": "team"},
        },
        headers=h,
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["rendered_prompt"] == "Hello team"
