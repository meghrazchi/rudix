"""AI response policy update fields and pipeline run lookup filters / missing-run updates."""

from __future__ import annotations

from uuid import uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.ai_response_policy.repositories.ai_response_policy import (
    AiResponsePolicyRepository,
)
from app.domains.pipeline.repositories.pipeline import PipelineRepository

policies = AiResponsePolicyRepository()
pipelines = PipelineRepository()


async def test_policy_update_applies_every_provided_field(db_session: AsyncSession) -> None:
    org, editor = uuid4(), uuid4()
    policy = await policies.create(db_session, organization_id=org, policy_name="Base")
    updated = await policies.update(
        db_session,
        policy,
        policy_name="Strict",
        description="No guessing",
        citation_mode="required",
        min_confidence_threshold=0.7,
        no_answer_behavior="refuse",
        grounded_verification_mode="strict",
        grounded_verification_threshold=0.8,
        stale_source_behavior="refuse",
        blocked_topics=["salary"],
        allowed_topics=["hr"],
        min_sources_required=2,
        disclaimer_text="Check sources",
        disclaimer_position="append",
        refusal_message="Cannot answer",
        updated_by_id=editor,
    )
    assert updated is policy
    assert (policy.policy_name, policy.description) == ("Strict", "No guessing")
    assert policy.citation_mode == "required" and policy.min_confidence_threshold == 0.7
    assert policy.no_answer_behavior == "refuse"
    assert policy.grounded_verification_mode == "strict"
    assert policy.grounded_verification_threshold == 0.8
    assert policy.stale_source_behavior == "refuse"
    assert policy.blocked_topics_json == ["salary"] and policy.allowed_topics_json == ["hr"]
    assert policy.min_sources_required == 2
    assert (policy.disclaimer_text, policy.disclaimer_position) == ("Check sources", "append")
    assert policy.refusal_message == "Cannot answer" and policy.updated_by_id == editor

    unchanged = await policies.update(db_session, policy)
    assert unchanged.policy_name == "Strict" and unchanged.refusal_message == "Cannot answer"


async def test_resolve_latest_pipeline_run_filters_by_chat_message_and_evaluation(
    db_session: AsyncSession,
) -> None:
    org = uuid4()
    message_id, eval_id = uuid4(), uuid4()
    chat_run = await pipelines.create_pipeline_run(
        db_session, organization_id=org, pipeline_type="chat.query", chat_message_id=message_id
    )
    eval_run = await pipelines.create_pipeline_run(
        db_session, organization_id=org, pipeline_type="evaluation.run", evaluation_run_id=eval_id
    )
    await pipelines.create_pipeline_run(db_session, organization_id=org, pipeline_type="chat.query")

    by_message = await pipelines.resolve_latest_pipeline_run(
        db_session, organization_id=org, chat_message_id=message_id
    )
    by_eval = await pipelines.resolve_latest_pipeline_run(
        db_session, organization_id=org, evaluation_run_id=eval_id
    )
    assert by_message is not None and by_message.id == chat_run.id
    assert by_eval is not None and by_eval.id == eval_run.id
    # Filters are organisation scoped.
    assert (
        await pipelines.resolve_latest_pipeline_run(
            db_session, organization_id=uuid4(), chat_message_id=message_id
        )
        is None
    )


async def test_update_pipeline_run_returns_none_for_unknown_run(
    db_session: AsyncSession,
) -> None:
    assert (
        await pipelines.update_pipeline_run(db_session, pipeline_run_id=uuid4(), status="completed")
        is None
    )
