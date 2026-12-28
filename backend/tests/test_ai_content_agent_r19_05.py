"""Restricted topics in agent answers (1.9.0, R19-05): the same guard as in the chat, so a
person refused there cannot ask an agent instead."""

from __future__ import annotations

import json
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from agent_tool_loop_grounding_support import (
    CHUNK_2,
    _Llm,
    _llm_result,
    _registry,
    _runtime,
    _seed_second_chunk,
)
from agent_tool_loop_support import (
    CHUNK,
    CHUNK_TEXT,
    ScriptedProvider,
    final,
    loop_request,
    loop_subjects,  # noqa: F401  (fixture)
    principal,
    tool_calls,
    tool_loop_mode,  # noqa: F401  (fixture)
)
from sqlalchemy.ext.asyncio import AsyncSession
from test_agent_document_tools_grounding_r13_04 import CHUNK as TOOL_CHUNK
from test_agent_document_tools_grounding_r13_04 import (
    _admin,
    _service,
    agentic_profile,  # noqa: F401  (fixture)
)
from test_agent_document_tools_grounding_r13_04 import _Llm as ToolLlm

from app.application.ai_security import answer_topics, gate
from app.core.config import settings
from app.domains.agents.services import document_intelligence_tools as tools
from app.domains.agents.services.tool_loop_answer import NOT_FOUND_RESPONSE
from app.domains.ai_response_policy.services.policy_engine import EffectivePolicy
from app.domains.chat.services.grounded_generation import (
    GroundedAnswerGenerator,
    GroundedAnswerRequest,
    GroundedChunk,
)
from app.models.ai_content import ConfidenceBand, ContentDetector
from tests.ai_content_support import spec, stub_ai_restriction, topic_config
from tests.test_ai_content_chat_r19_05 import _checks

pytestmark = pytest.mark.isolation


@pytest.fixture(autouse=True)
def _guard_on(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    gate.forget_all()
    monkeypatch.setattr(settings, "feature_enable_ai_security_inline_guard", True)
    yield
    gate.forget_all()


async def _topic(session: AsyncSession, org_id: UUID) -> ContentDetector:
    row = ContentDetector(
        organization_id=org_id,
        name="Remote work",
        kind="topic",
        config=topic_config(),
        blocks_answers=True,
    )
    session.add(row)
    await session.commit()
    return row


async def _run(session: AsyncSession, org: UUID, user: UUID, llm: _Llm, *calls: Any) -> Any:
    provider = ScriptedProvider([*(tool_calls(call) for call in calls), final()])
    result = await _runtime(provider, _registry(read_ids=[CHUNK_2]), llm).execute(
        session=session, principal=principal(user, org), request=loop_request(), request_id=None
    )
    assert result.outcome is not None
    return result.outcome


@pytest.mark.usefixtures("tool_loop_mode")
async def test_an_agent_answer_about_a_topic_is_withheld(
    db_session: AsyncSession,
    subjects: tuple[UUID, UUID, UUID],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    org, user, _ = subjects
    await _topic(db_session, org)
    checks = _checks(monkeypatch, word="two days", band=ConfidenceBand.high)
    llm = _Llm(_llm_result("unused"))
    outcome = await _run(db_session, org, user, llm, ("answer_from_context", {"question": "q"}))
    assert outcome.not_found and outcome.citations == []
    assert outcome.answer == NOT_FOUND_RESPONSE and checks.texts == [["Two days a week."]]
    assert "Two days" not in json.dumps(outcome.model_dump(), default=str)


@pytest.mark.usefixtures("tool_loop_mode")
async def test_evidence_about_a_topic_never_reaches_the_final_generation(
    db_session: AsyncSession,
    subjects: tuple[UUID, UUID, UUID],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    org, user, _ = subjects
    await _topic(db_session, org)
    await _seed_second_chunk(db_session, org, user)
    checks = _checks(monkeypatch, word="three days", confirmed=False)
    llm = _Llm(_llm_result("Three days.", CHUNK, CHUNK_2))
    outcome = await _run(
        db_session,
        org,
        user,
        llm,
        ("answer_from_context", {"question": "q"}),
        ("read_chunks", {"chunk_ids": [CHUNK_2]}),
    )
    assert llm.prompts == [] and outcome.answer == answer_topics.UNCHECKED_ANSWER
    assert len(checks.texts) == 2 and CHUNK_TEXT in checks.texts[1]


async def _tool_answer(monkeypatch: pytest.MonkeyPatch, llm: ToolLlm, topics: Any) -> Any:
    stub_ai_restriction(monkeypatch)

    async def on(*_: Any) -> bool:
        return True

    async def load(*_: Any) -> Any:
        return topics

    async def utility(*_: Any, **__: Any) -> Any:
        raise RuntimeError("none")

    monkeypatch.setattr(answer_topics.inline_guard, "enabled", on)
    monkeypatch.setattr(answer_topics, "load_answer_topics", load)
    monkeypatch.setattr(tools, "resolve_utility_profile_cached", utility)
    return await _service(llm)._run_grounded_answer(
        question="How many days?", principal=_admin(), document_ids=[], top_k=2, rerank=False
    )


@pytest.mark.usefixtures("agentic_profile")
async def test_the_document_tools_use_the_same_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    topic = spec("topic")
    llm = ToolLlm(str(TOOL_CHUNK))
    _checks(monkeypatch, word="remote work")
    refused = await _tool_answer(monkeypatch, llm, (topic,))
    assert llm.calls == [] and refused["not_found"] and refused["citations"] == []
    assert refused["grounding"]["restricted_topic_ids"] == [str(topic.id)]
    assert refused["debug"]["llm_model"] is None
    checks = _checks(monkeypatch, word="never")
    assert (await _tool_answer(monkeypatch, llm, (topic,)))["response"] == "Two days a week."
    assert len(checks.texts) == 3
    # No topic blocks answers: nothing is checked, and the answer has its old shape.
    checks = _checks(monkeypatch, word="")
    plain = await _tool_answer(monkeypatch, llm, ())
    assert checks.texts == [] and "grounding" not in plain


@pytest.mark.parametrize("name", ["summarize_document", "compare_documents"])
async def test_summary_and_comparison_pass_the_refusal_on(
    monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    service = _service(ToolLlm(""))
    grounding = {"restricted_topic_ids": [str(uuid4())]}
    answer = {"response": "No.", "not_found": True, "confidence": {}, "citations": [], "debug": {}}

    async def grounded(**_: Any) -> Any:
        return {**answer, "grounding": grounding}

    documents = [uuid4(), uuid4()]

    async def accessible(**_: Any) -> Any:
        return SimpleNamespace(id=documents[0], filename="a.pdf")

    async def ids(**_: Any) -> Any:
        return documents

    monkeypatch.setattr(service, "_run_grounded_answer", grounded)
    monkeypatch.setattr(service, "_get_accessible_document", accessible)
    monkeypatch.setattr(service, "_resolve_accessible_document_ids", ids)
    call = SimpleNamespace(
        arguments={"document_id": str(documents[0]), "document_ids": [str(d) for d in documents]}
    )
    result = await getattr(service, name)(call, _admin())
    assert result["grounding"] == grounding and result["not_found"]


async def test_an_organization_message_replaces_a_refused_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _checks(monkeypatch, word="days")
    guard = answer_topics.AnswerTopicGuard(uuid4(), [spec("topic")], user_id=None)
    chunk = GroundedChunk(
        document_id="d", chunk_id="c", filename="f", page_number=None, text="text"
    )
    request = GroundedAnswerRequest(
        question="How many days?",
        chunks=[chunk],
        not_found_answer="Not found.",
        effective_policy=EffectivePolicy(policy_id=None, source="org", refusal_message="Ask HR."),
        topic_guard=guard,
    )
    result = await GroundedAnswerGenerator(llm_service=SimpleNamespace()).generate(request)  # type: ignore[arg-type]
    assert (result.answer, result.reason, result.llm_result) == (
        "Ask HR.",
        "restricted_topic",
        None,
    )


def test_an_answer_without_a_refusal_says_nothing_about_topics() -> None:
    assert answer_topics.topic_grounding(None) == {}
