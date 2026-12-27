"""R05-02: SQL statement budget of one grounded HTTP chat question on the pipeline.

The baseline below was measured on this branch (SQLite, one indexed chunk, default flags,
prompt templates already seeded) and is an upper bound: a change that adds statements to
the chat path has to raise it deliberately. Every statement before the final write is a
read; the chat session row is only written by stage 10.
"""

from __future__ import annotations

import pytest
from chat_b2_support import install_fake_redis
from chat_golden_providers import RecordingChatProvider, install_providers
from chat_golden_support import SeedDoc, seed_documents
from httpx import AsyncClient
from query_count import count_queries
from sqlalchemy.ext.asyncio import AsyncSession
from test_chat_golden_transcripts import QUESTION, TEXT_A, GoldenWorld
from test_chat_query_api import (
    _auth_headers,
    _seed_principal,
    chat_query_client,  # noqa: F401  (pytest fixture re-export)
)

from app.auth.token_codec import create_app_access_token
from app.domains.prompt_templates.services.prompt_template_service import PromptTemplateService
from app.models.enums import OrganizationRole

pytestmark = [pytest.mark.asyncio]

# Measured on this branch: 46 statements for one grounded question, authentication included
# (the legacy body sent the same number). Raise it deliberately, never silently.
# R05-07 (B1): +4 for the token-quota increment (QuotaType.tokens) in stage 10: the quota
# policy and usage reads, the upsert, and the returned row. Measured: 50.
# R09-02 (0.9.0, A2): +1 without Redis for the organisation login policy read by the MFA
# principal check (cached per organisation; the warm budget below is unchanged). Measured: 51.
# R12-02 (1.2.0): +1 without Redis for the organisation's ``utility`` model profile read.
# R12-03 (1.2.0): +1 without Redis for the organisation's ``rerank`` model profile read (both
# are cached per organisation; the warm budget below is unchanged). Measured: 53.
# R17-03 (1.7.0): +1 for the organization lifecycle state read that refuses writes in a
# read-only or importing organization (non-GET requests only). Measured: 54.
# Token efficiency: +1 without Redis for the organization's token profile read (cached per
# organization; the warm budget below is unchanged). Measured: 55.
# Citation places: +3 for the cited chunks and the pages around them, which give the page the
# quote is on (+2 for documents indexed with ``source_regions``). Measured: 57.
# File relations: +1 for the relations of the found files (one query for all of them).
# Measured: 58.
GROUNDED_HTTP_QUESTION_STATEMENT_BASELINE = 58
# R05-05 (B2), exit criterion "12 or fewer statements per chat request": with warm caches
# (Redis up, a second identical question, a login-shaped token whose subject is the user
# id) the configuration reads, the auth principal snapshot, and the quota policy reads are
# served from the cache. Measured: 30. The target of 12 is NOT reached; what remains is
#   1  quota usage counter read (stage 1; counters are never cached)
#  11  document access and scope: source scope, read and cite authorisation (documents,
#      collections, collection_documents, resource grants and denies, custom role),
#      provenance (source_references) and chunk metadata (document_chunks)
#  18  the stage 10 write: chat_sessions, two chat_messages, trust-metadata UPDATE,
#      citations, usage_events, audit_logs (five of these INSERTs re-read their row), and
#      the questions and tokens quota increments (read, upsert, re-read each).
WARM_GROUNDED_HTTP_QUESTION_STATEMENT_BUDGET = 30
_WRITE_PREFIXES = ("INSERT", "UPDATE", "DELETE")


async def test_grounded_http_question_statement_count_and_read_only_until_persist(
    chat_query_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = RecordingChatProvider()
    install_providers(monkeypatch, provider)
    user, organization, _ = await _seed_principal(db_session)
    world = GoldenWorld(
        user=user,
        organization=organization,
        role=OrganizationRole.member,
        provider=provider,
        payload={"question": QUESTION, "top_k": 3, "rerank": False},
    )
    await seed_documents(db_session, world, [SeedDoc("a", TEXT_A, 0.92)])
    # The answer template is seeded lazily on an organisation's first question.
    await PromptTemplateService().ensure_default_templates(
        db_session, organization_id=organization.id
    )
    await db_session.commit()
    token = create_app_access_token(
        subject=user.external_auth_id,
        organization_id=str(organization.id),
        expires_in_seconds=600,
    )

    async with count_queries(db_session) as counter:
        response = await chat_query_client.post(
            "/api/v1/chat",
            headers=_auth_headers(token=token, organization_id=str(organization.id)),
            json=world.payload,
        )

    assert response.status_code == 200, response.text
    assert response.json()["not_found"] is False
    statements = [s.lstrip().upper() for s in counter.statements]
    first_write = next(
        index for index, statement in enumerate(statements) if statement.startswith("INSERT")
    )
    assert "CHAT_SESSIONS" in statements[first_write]
    before_persist = statements[:first_write]
    assert not [s for s in before_persist if s.startswith(_WRITE_PREFIXES)]
    assert counter.count <= GROUNDED_HTTP_QUESTION_STATEMENT_BASELINE, counter.statements


async def test_warm_cache_grounded_http_question_statement_budget(
    chat_query_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    install_fake_redis(monkeypatch)
    provider = RecordingChatProvider()
    install_providers(monkeypatch, provider)
    user, organization, _ = await _seed_principal(db_session)
    world = GoldenWorld(
        user=user,
        organization=organization,
        role=OrganizationRole.member,
        provider=provider,
        payload={"question": QUESTION, "top_k": 3, "rerank": False},
    )
    await seed_documents(db_session, world, [SeedDoc("a", TEXT_A, 0.92)])
    await PromptTemplateService().ensure_default_templates(
        db_session, organization_id=organization.id
    )
    await db_session.commit()
    # Login issues tokens whose subject is the user id; that is the cacheable principal.
    token = create_app_access_token(
        subject=str(user.id), organization_id=str(organization.id), expires_in_seconds=600
    )
    headers = _auth_headers(token=token, organization_id=str(organization.id))
    warm_up = await chat_query_client.post("/api/v1/chat", headers=headers, json=world.payload)
    assert warm_up.status_code == 200, warm_up.text

    async with count_queries(db_session) as counter:
        response = await chat_query_client.post("/api/v1/chat", headers=headers, json=world.payload)

    assert response.status_code == 200, response.text
    assert response.json()["not_found"] is False
    tables = " ".join(counter.statements).lower()
    for cached in (
        "org_ai_response_policies",
        "prompt_templates",
        "rag_profiles",
        "org_model_profiles",
        "org_quota_policy",
        "org_feature_flag_overrides",
        "auth_refresh_sessions",
        "org_login_policies",
    ):
        assert cached not in tables, cached
    assert counter.count <= WARM_GROUNDED_HTTP_QUESTION_STATEMENT_BUDGET, counter.statements
