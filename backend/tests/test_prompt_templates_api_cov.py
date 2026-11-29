"""Extra HTTP coverage for /prompt-templates: conflicts, 404s, preview variants."""

from __future__ import annotations

import pytest

import tests.cov_http_helpers  # noqa: F401  (sets required env before app imports)
from app.models.enums import OrganizationRole
from tests import test_prompt_templates_f151 as base

prompt_client = base.prompt_client
_api = base._api
KEY = "answer_generation"


async def _admin(db):
    _user, org, token = await base._seed_principal(db, role=OrganizationRole.admin, prefix="ptcov")
    return org, base._headers(token=token, organization_id=str(org.id))


@pytest.mark.asyncio
async def test_unknown_template_and_version_return_404(prompt_client, db_session):
    _, h = await _admin(db_session)

    for method, path, body in [
        ("get", "/prompt-templates/not_a_template", None),
        ("post", "/prompt-templates/not_a_template/drafts", {}),
        ("post", "/prompt-templates/not_a_template/rollback", {"version_number": 1}),
        ("post", "/prompt-templates/not_a_template/preview", {}),
    ]:
        kwargs = {"headers": h}
        if body is not None:
            kwargs["json"] = body
        r = await getattr(prompt_client, method)(_api(path), **kwargs)
        assert r.status_code == 404, path
        assert r.json()["detail"] == "Prompt template not found"

    # drafting from a version that does not exist
    r = await prompt_client.post(
        _api(f"/prompt-templates/{KEY}/drafts"), json={"source_version_number": 99}, headers=h
    )
    assert r.status_code == 404 and r.json()["detail"] == "Prompt template version not found"
    r = await prompt_client.patch(
        _api(f"/prompt-templates/{KEY}/versions/99"), json={"content": "x"}, headers=h
    )
    assert r.status_code == 404
    r = await prompt_client.post(
        _api(f"/prompt-templates/{KEY}/versions/99/submit-review"), headers=h
    )
    assert r.status_code == 404
    r = await prompt_client.post(
        _api(f"/prompt-templates/{KEY}/versions/99/publish"), json={}, headers=h
    )
    assert r.status_code == 404
    r = await prompt_client.post(
        _api(f"/prompt-templates/{KEY}/rollback"), json={"version_number": 99}, headers=h
    )
    assert r.status_code == 404
    r = await prompt_client.post(
        _api(f"/prompt-templates/{KEY}/preview"), json={"version_number": 99}, headers=h
    )
    assert r.status_code == 404


@pytest.mark.asyncio
async def test_state_conflicts(prompt_client, db_session):
    _, h = await _admin(db_session)

    # version 1 is the published default: it cannot be re-submitted, re-published or
    # used as a rollback target while it is already the active version
    r = await prompt_client.post(
        _api(f"/prompt-templates/{KEY}/versions/1/submit-review"), headers=h
    )
    assert r.status_code == 409
    assert r.json()["detail"] == "Published prompt versions cannot be changed"
    r = await prompt_client.post(
        _api(f"/prompt-templates/{KEY}/versions/1/publish"), json={}, headers=h
    )
    assert r.status_code == 409
    assert r.json()["detail"] == "Prompt version is already published"
    r = await prompt_client.post(
        _api(f"/prompt-templates/{KEY}/rollback"), json={"version_number": 1}, headers=h
    )
    assert r.status_code == 409
    assert r.json()["detail"] == "Template is already using the requested version"

    # a draft is not a valid rollback target
    draft = await prompt_client.post(
        _api(f"/prompt-templates/{KEY}/drafts"), json={"change_note": "  note  "}, headers=h
    )
    assert draft.status_code == 201
    assert draft.json()["change_note"] == "note"
    assert draft.json()["is_active"] is False
    r = await prompt_client.post(
        _api(f"/prompt-templates/{KEY}/rollback"),
        json={"version_number": draft.json()["version_number"]},
        headers=h,
    )
    assert r.status_code == 409
    assert r.json()["detail"] == "Rollback target must be a published version"

    # invalid draft content is rejected as 422 on update
    bad = await prompt_client.patch(
        _api(f"/prompt-templates/{KEY}/versions/{draft.json()['version_number']}"),
        json={"content": "Hello {{ undeclared_variable }}"},
        headers=h,
    )
    assert bad.status_code == 422
    assert "undeclared_variable" in bad.json()["detail"]


@pytest.mark.asyncio
async def test_preview_variants(prompt_client, db_session):
    _, h = await _admin(db_session)
    url = _api("/prompt-templates/summarization/preview")

    ok = await prompt_client.post(
        url,
        json={
            "content": "Focus on {{ focus }} for {{ audience }}.",
            "variables": [
                {"name": "focus", "required": True},
                {"name": "audience", "required": False, "default": "everyone"},
            ],
            "variable_schema": {
                "type": "object",
                "properties": {"focus": {"type": "string"}, "audience": {"type": "string"}},
                "additionalProperties": False,
                "required": ["focus"],
            },
            "context": {"focus": "risk", "audience": "execs"},
        },
        headers=h,
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["rendered_prompt"] == "Focus on risk for execs."
    assert ok.json()["template_key"] == "summarization"
    assert ok.json()["context"]["focus"] == "risk"

    # an explicit version number previews that stored version
    stored = await prompt_client.post(url, json={"version_number": 1}, headers=h)
    assert stored.status_code == 200, stored.text
    assert stored.json()["version_number"] == 1
    assert stored.json()["rendered_prompt"]

    # missing required variable is a safe 422, not a 500
    missing = await prompt_client.post(
        url,
        json={
            "content": "Need {{ zzz_var }}",
            "variables": [{"name": "zzz_var", "required": True}],
            "variable_schema": {
                "type": "object",
                "properties": {"zzz_var": {"type": "string"}},
                "required": ["zzz_var"],
            },
        },
        headers=h,
    )
    assert missing.status_code == 422


@pytest.mark.asyncio
async def test_template_management_org_isolation_and_roles(prompt_client, db_session):
    _org_a, ha = await _admin(db_session)
    draft = await prompt_client.post(
        _api(f"/prompt-templates/{KEY}/drafts"), json={"change_note": "A only"}, headers=ha
    )
    assert draft.status_code == 201

    _, hb = await _admin(db_session)
    detail = await prompt_client.get(_api(f"/prompt-templates/{KEY}"), headers=hb)
    assert detail.status_code == 200
    versions = detail.json()["versions"]
    assert versions["total"] == 1
    assert all(v["change_note"] != "A only" for v in versions["items"])

    _, _, member_token = await base._seed_principal(
        db_session, role=OrganizationRole.member, prefix="ptmember"
    )
    r = await prompt_client.get(
        _api("/prompt-templates"),
        headers={"Authorization": f"Bearer {member_token}"},
    )
    assert r.status_code in (401, 403)

    listing = await prompt_client.get(
        _api("/prompt-templates"), headers=hb, params={"limit": 2, "offset": 1}
    )
    assert listing.status_code == 200
    assert listing.json()["limit"] == 2 and listing.json()["offset"] == 1
    assert len(listing.json()["items"]) == 2
