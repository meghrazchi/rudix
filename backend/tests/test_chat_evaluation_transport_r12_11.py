"""Evaluation transport of the chat pipeline (1.2.0, R12-11): the real pipeline, no chat
rows, no quota, usage tagged ``evaluation``, document access and organisation scoping kept,
result caches bypassed in a cold run."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from test_chat_query_api import (
    _inject_providers,
    _seed_principal,
    _seed_quota_policy,
    chat_query_client,  # noqa: F401  (pytest fixture re-export)
)
from test_chat_transport_parity import (
    ANSWER,
    QUESTION,
    _question_usage,
    _seed_two_documents,
    _SessionLocalOverride,
)

from app.application.chat.pipeline.context import ChatContext
from app.application.chat.pipeline.errors import ChatPipelineError
from app.application.chat.pipeline.pipeline import ChatPipeline
from app.application.chat.pipeline.stages import evaluation_persist
from app.application.chat.pipeline.stages.evaluation_persist import (
    EVALUATION_USAGE_EVENT,
    EvaluationPersistStage,
)
from app.application.chat.pipeline.stages.persist import PersistStage
from app.application.chat.transports import evaluation as evaluation_transport
from app.application.chat.transports.evaluation import (
    EVALUATION_TRANSPORT,
    evaluation_stages,
    run_evaluation_query,
)
from app.auth.models import AuthenticatedPrincipal
from app.core.result_cache_bypass import namespace_bypassed
from app.domains.chat.schemas.chat import ChatQueryRequest
from app.models.authorization import ResourceAccessDeny
from app.models.chat import ChatMessage, ChatSession
from app.models.enums import OrganizationRole
from app.models.usage import UsageEvent

pytestmark = [pytest.mark.isolation, pytest.mark.asyncio]


def _principal(user: Any, organization: Any, role: OrganizationRole) -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal(
        user_id=str(user.id),
        organization_id=str(organization.id),
        roles=[role.value],
        auth_provider="app",
    )


async def _run(
    db_session: AsyncSession,
    principal: AuthenticatedPrincipal,
    *,
    payload: ChatQueryRequest | None = None,
    usage_user_id: Any = None,
    run_id: Any = None,
    store_answer: bool = True,
) -> ChatContext:
    return await run_evaluation_query(
        principal=principal,
        payload=payload or ChatQueryRequest(question=QUESTION, top_k=3, rerank=False),
        evaluation_run_id=run_id or uuid4(),
        usage_user_id=usage_user_id,
        request_id="eval-req",
        store_answer=store_answer,
        session_factory=_SessionLocalOverride(db_session),
    )


async def test_evaluation_stages_replace_only_persistence() -> None:
    run_id = uuid4()
    stages = list(evaluation_stages(evaluation_run_id=run_id, usage_user_id=None))
    assert isinstance(stages[-1], EvaluationPersistStage)
    assert not any(isinstance(stage, PersistStage) for stage in stages)
    assert [stage.name for stage in stages][:3] == ["authorize", "guard", "resolve_config"]


async def test_answers_without_chat_rows_or_quota_and_tags_usage(
    chat_query_client: Any,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user, organization, _ = await _seed_principal(db_session, role=OrganizationRole.admin)
    await _seed_two_documents(db_session, organization=organization, user=user)
    # An exhausted question quota does not stop an evaluation question.
    await _seed_quota_policy(
        db_session,
        organization_id=organization.id,
        limits={"questions": {"soft_limit": 0, "hard_limit": 0, "reset_window": "per_day"}},
    )
    _inject_providers(monkeypatch, answer=ANSWER)
    before = await _question_usage(db_session, organization.id)
    run_id = uuid4()

    ctx = await _run(
        db_session,
        _principal(user, organization, OrganizationRole.admin),
        usage_user_id=user.id,
        run_id=run_id,
    )

    assert ctx.request.transport == EVALUATION_TRANSPORT
    assert not ctx.generation.not_found
    assert ctx.generation.answer.startswith("Employees receive twenty days")
    assert ctx.ledger.totals().prompt_tokens > 0
    assert ctx.persist.assistant_message is not None
    assert await db_session.scalar(select(func.count()).select_from(ChatMessage)) == 0
    assert await db_session.scalar(select(func.count()).select_from(ChatSession)) == 0
    assert await _question_usage(db_session, organization.id) == before
    events = (await db_session.scalars(select(UsageEvent))).all()
    assert [event.event_type for event in events] == [EVALUATION_USAGE_EVENT]
    event = events[0]
    assert event.user_id == user.id
    assert event.organization_id == organization.id
    assert event.task_type == "evaluation"
    assert event.metadata_json["usage_tag"] == "evaluation"
    assert event.metadata_json["evaluation_run_id"] == str(run_id)
    assert "generate" in event.metadata_json["stage_costs"]
    # Operational metadata only: no question or answer text in the usage row.
    serialized = str(event.metadata_json)
    assert QUESTION not in serialized and "twenty days" not in serialized


@pytest.mark.parametrize("store_answer", [True, False])
async def test_store_answer_controls_the_answer_cache_store(
    store_answer: bool,
    chat_query_client: Any,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user, organization, _ = await _seed_principal(db_session, role=OrganizationRole.admin)
    await _seed_two_documents(db_session, organization=organization, user=user)
    _inject_providers(monkeypatch, answer=ANSWER)
    stored: list[ChatContext] = []

    async def _store(ctx: ChatContext) -> None:
        stored.append(ctx)

    monkeypatch.setattr(evaluation_persist, "store_answer_in_cache", _store)

    ctx = await _run(
        db_session,
        _principal(user, organization, OrganizationRole.admin),
        store_answer=store_answer,
    )

    # A run with setting overrides (store_answer=False) never writes to the answer cache.
    assert stored == ([ctx] if store_answer else [])
    assert ctx.persist.assistant_message is not None


async def test_document_access_rules_apply(
    chat_query_client: Any,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user, organization, _ = await _seed_principal(db_session, role=OrganizationRole.member)
    _doc_a, doc_b = await _seed_two_documents(db_session, organization=organization, user=user)
    db_session.add(
        ResourceAccessDeny(
            organization_id=organization.id,
            user_id=user.id,
            principal_type="user",
            principal_value=str(user.id),
            resource_type="document",
            resource_id=str(doc_b.id),
            action="cite",
            status="active",
        )
    )
    await db_session.commit()
    _inject_providers(monkeypatch, answer=ANSWER)

    ctx = await _run(db_session, _principal(user, organization, OrganizationRole.member))

    assert {citation.filename for citation in ctx.generation.citations} <= {"a.pdf"}
    assert all(chunk.filename != "b.pdf" for chunk in ctx.retrieval.selected_chunks)


async def test_other_organizations_document_is_refused_with_a_safe_code(
    chat_query_client: Any,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user, organization, other_org = await _seed_principal(db_session, role=OrganizationRole.admin)
    other_user, other_primary, _ = await _seed_principal(db_session, role=OrganizationRole.admin)
    other_doc, _ = await _seed_two_documents(
        db_session, organization=other_primary, user=other_user
    )
    _inject_providers(monkeypatch, answer=ANSWER)

    with pytest.raises(ChatPipelineError) as raised:
        await _run(
            db_session,
            _principal(user, organization, OrganizationRole.admin),
            payload=ChatQueryRequest(question=QUESTION, document_ids=[str(other_doc.id)]),
        )

    assert raised.value.code == "document_not_found"
    assert raised.value.status_code == 404
    assert other_org.id != organization.id
    assert await db_session.scalar(select(func.count()).select_from(UsageEvent)) == 0


async def test_usage_write_failure_is_a_safe_error(
    chat_query_client: Any,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user, organization, _ = await _seed_principal(db_session, role=OrganizationRole.admin)
    await _seed_two_documents(db_session, organization=organization, user=user)
    _inject_providers(monkeypatch, answer=ANSWER)

    async def _fail(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("secret connection string")

    monkeypatch.setattr(
        evaluation_transport.default_deps.usage_repository, "create_usage_event", _fail
    )

    with pytest.raises(ChatPipelineError) as raised:
        await _run(db_session, _principal(user, organization, OrganizationRole.admin))

    assert raised.value.code == "evaluation_usage_failed"
    assert "secret" not in raised.value.message


@pytest.mark.parametrize(("cache_mode", "bypassed"), [("cold", True), ("warm", False)])
async def test_cache_mode_controls_the_result_cache_bypass(
    cache_mode: str, bypassed: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, Any] = {}

    async def _fake_run(self: ChatPipeline, *args: Any) -> str:
        seen["bypassed"] = namespace_bypassed("chat_answer")
        seen["transport"] = args[2]
        return "ctx"

    monkeypatch.setattr(ChatPipeline, "run", _fake_run)
    principal = AuthenticatedPrincipal(
        user_id=str(uuid4()), organization_id=str(uuid4()), auth_provider="evaluation"
    )

    result = await run_evaluation_query(
        principal=principal,
        payload=ChatQueryRequest(question="q"),
        evaluation_run_id=uuid4(),
        usage_user_id=None,
        request_id=None,
        cache_mode=cache_mode,  # type: ignore[arg-type]
    )

    assert result == "ctx"
    assert seen == {"bypassed": bypassed, "transport": EVALUATION_TRANSPORT}
    assert not namespace_bypassed("chat_answer")


async def test_no_quota_hook_is_a_no_op() -> None:
    assert await evaluation_transport._no_quota(object(), organization_id=uuid4()) is None


async def test_cancelled_question_usage_is_booked_on_the_evaluation_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, Any] = {}

    async def _fake_run(self: ChatPipeline, *args: Any) -> str:
        seen["target"] = self._cancelled_usage
        return "ctx"

    monkeypatch.setattr(ChatPipeline, "run", _fake_run)
    run_id = uuid4()
    # A service-account run: the synthetic principal's user id is the run id.
    principal = AuthenticatedPrincipal(
        user_id=str(run_id), organization_id=str(uuid4()), auth_provider="evaluation"
    )

    await run_evaluation_query(
        principal=principal,
        payload=ChatQueryRequest(question="q"),
        evaluation_run_id=run_id,
        usage_user_id=None,
        request_id=None,
    )

    target = seen["target"]
    assert target.event_type == EVALUATION_USAGE_EVENT
    assert target.task_type == "evaluation"
    assert target.user_id is None  # never the run id, which is no users row
    assert target.extra_metadata == {"usage_tag": "evaluation", "evaluation_run_id": str(run_id)}
