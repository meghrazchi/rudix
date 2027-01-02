"""Workflow runs in the worker: fixed steps, report, continuing, and trying again."""

from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

import pytest
from agent_tool_loop_grounding_support import _Verifier
from agent_worker_support import (
    AgentWorkerEnv,
    Seeded,
    WorkerKilled,
    add_user,
    agent_env,  # noqa: F401  (fixture)
    api_client,
    headers_for,
)
from agent_workflow_support import (
    CHUNK_NEW,
    CHUNK_OLD,
    DOC_NEW,
    DOC_OLD,
    HIDDEN,
    TEXT_OLD,
    Workflow,
    build_workflow,
    comparison_answer,
    seed_env,
)
from redis_fakes import FakeRedis
from sqlalchemy import select

from app.application.agents import run_retry
from app.core.config import settings
from app.domains.agents.services.run_stream import buffer_key
from app.domains.chat.services.llm_service import TransientLLMServiceError
from app.models.agent import AgentRun
from app.models.enums import OrganizationRole
from app.models.usage import AuditLog
from app.workers import async_runtime
from app.workers.async_runtime import run_async

TASK = "Compare the remote work rules"
STEPS = ["read_documents", "draft_sections", "check_sources", "build_report"]


@pytest.fixture(autouse=True)
def _fresh_worker_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(async_runtime, "_worker_loop", None)


def _start(env: AgentWorkerEnv, **kwargs: Any) -> tuple[Seeded, Workflow]:
    seeded = env.seed()
    run_async(seed_env(env, seeded))
    workflow = build_workflow(env.factory, **{"answer": comparison_answer(), **kwargs})
    env.use_runtime(workflow.runtime)
    return seeded, workflow


def _submit(env: AgentWorkerEnv, seeded: Seeded, **request: Any) -> UUID:
    return env.submit(
        seeded,
        **{
            "objective": TASK,
            "mode": "auto",
            "workflow_type": "policy_comparison",
            "document_ids": [DOC_OLD, DOC_NEW],
            **request,
        },
    )


def test_a_comparison_ends_with_a_report_from_one_model_call(
    agent_env: AgentWorkerEnv,  # noqa: F811
) -> None:
    seeded, workflow = _start(agent_env)
    run_id = _submit(agent_env, seeded)
    agent_env.execute(run_id, seeded.organization_id)

    run = agent_env.run(run_id)
    assert run.status == "completed", run.error_details_json
    assert [step.step_name for step in agent_env.steps(run_id)] == ["plan", *STEPS]
    assert len(workflow.llm.prompts) == 1
    outcome = run.outcome_json
    assert outcome["mode"] == "compare" and outcome["not_found"] is False
    assert [item["chunk_id"] for item in outcome["citations"]] == [CHUNK_OLD, CHUNK_NEW]
    report = outcome["report"]
    differences, similar, conflicts = report["sections"]
    assert differences["title"] == "Differences" and differences["sources"] == [1, 2]
    assert [item["citation_numbers"] for item in differences["sentence_sources"]] == [[1], [2]]
    first = differences["sentence_sources"][0]
    assert differences["body"][first["start"] : first["end"]].startswith("The 2024 policy")
    assert similar["sentence_sources"][0]["citation_numbers"] == [1, 2]
    # A section without one sourced sentence is not shown as a finding.
    assert conflicts["not_found"] is True and conflicts["reason"] == "no_source"
    last = agent_env.steps(run_id)[-1].outputs_json
    assert HIDDEN not in last["response"] and "## Differences" in last["response"]
    assert [item["passages"] for item in report["documents"]] == [1, 1]
    assert report["left_out"] == 0
    assert run.costs_json["total_tokens"] == 7 + 220 + 10


def test_steps_store_no_question_and_no_second_copy(
    agent_env: AgentWorkerEnv,  # noqa: F811
) -> None:
    seeded, _ = _start(agent_env)
    run_id = _submit(agent_env, seeded)
    agent_env.execute(run_id, seeded.organization_id)
    check = agent_env.steps(run_id)[3].inputs_json["arguments"]
    assert check["drafts"] == check["reading"] == "from_previous_step"
    for call in agent_env.tool_calls(run_id):
        assert TASK not in str(call.arguments_json)
        assert TEXT_OLD not in str(call.arguments_json)


def test_without_chosen_documents_the_run_finds_them(
    agent_env: AgentWorkerEnv,  # noqa: F811
) -> None:
    seeded, _ = _start(agent_env)
    run_id = _submit(agent_env, seeded, document_ids=[])
    agent_env.execute(run_id, seeded.organization_id)
    assert agent_env.run(run_id).status == "completed"
    names = [step.step_name for step in agent_env.steps(run_id)]
    assert names == ["plan", "discover_documents", *STEPS]


def test_a_comparison_needs_two_documents(agent_env: AgentWorkerEnv) -> None:  # noqa: F811
    seeded, workflow = _start(agent_env)
    run_id = _submit(agent_env, seeded, document_ids=[DOC_OLD])
    agent_env.execute(run_id, seeded.organization_id)
    run = agent_env.run(run_id)
    assert run.status == "failed"
    assert run.error_details_json["code"] == "validation_failed"
    assert workflow.llm.prompts == []


def test_an_empty_choice_of_sources_never_becomes_all_documents(
    agent_env: AgentWorkerEnv,  # noqa: F811
) -> None:
    seeded, workflow = _start(agent_env)
    scope = {"mode": "collections", "collection_ids": [str(uuid4())]}
    run_id = _submit(agent_env, seeded, document_ids=[], source_scope=scope)
    agent_env.execute(run_id, seeded.organization_id)
    run = agent_env.run(run_id)
    assert run.status == "failed"
    assert run.error_details_json["code"] == "validation_failed"
    assert workflow.search.questions == [] and workflow.llm.prompts == []


def test_documents_of_another_organization_are_never_read(
    agent_env: AgentWorkerEnv,  # noqa: F811
) -> None:
    owner, workflow = _start(agent_env)
    stranger = agent_env.seed()
    run_id = _submit(agent_env, stranger)
    agent_env.execute(run_id, stranger.organization_id)
    run = agent_env.run(run_id)
    assert owner.organization_id != stranger.organization_id
    assert run.status == "failed" and run.outcome_json == {}
    assert workflow.search.searched == [] and workflow.llm.prompts == []


def test_the_verifier_reads_only_what_a_section_cites(
    agent_env: AgentWorkerEnv,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "feature_enable_grounded_answer_verification", True)
    seen: list[list[str]] = []

    class _Seeing(_Verifier):
        async def verify(self, **kwargs: Any) -> Any:
            seen.append([chunk.chunk_id for chunk in kwargs["chunks"]])
            return await super().verify(**kwargs)

    verifier = _Seeing("- The 2024 policy allows two days a week.", 1)
    seeded, _ = _start(agent_env, verifier=verifier)
    run_id = _submit(agent_env, seeded)
    agent_env.execute(run_id, seeded.organization_id)
    run = agent_env.run(run_id)
    # Two sections had something to check, the third had no sourced sentence.
    assert verifier.calls == 2 and seen == [[CHUNK_OLD, CHUNK_NEW]] * 2
    assert "three days" not in str(run.outcome_json["report"]["sections"])


def test_a_section_the_verifier_empties_is_reported_as_not_found(
    agent_env: AgentWorkerEnv,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "feature_enable_grounded_answer_verification", True)
    seeded, _ = _start(agent_env, verifier=_Verifier("", 2))
    run_id = _submit(agent_env, seeded)
    agent_env.execute(run_id, seeded.organization_id)
    run = agent_env.run(run_id)
    assert run.status == "completed" and run.outcome_json["not_found"] is True
    assert all(section["not_found"] for section in run.outcome_json["report"]["sections"])
    assert "two days" not in str(run.outcome_json)


def test_a_section_without_any_backed_statement_is_left_out(
    agent_env: AgentWorkerEnv,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "feature_enable_grounded_answer_verification", True)
    seeded, _ = _start(agent_env, verifier=_Verifier("- Bananas ripen in spring.", 1))
    run_id = _submit(agent_env, seeded)
    agent_env.execute(run_id, seeded.organization_id)
    report = agent_env.run(run_id).outcome_json["report"]
    assert {section["reason"] for section in report["sections"]} == {"no_source"}
    assert report["removed"] == 2 and "Bananas" not in str(report)


def test_a_killed_worker_goes_on_without_paying_twice(
    agent_env: AgentWorkerEnv,  # noqa: F811
) -> None:
    seeded, workflow = _start(agent_env)
    run_id = _submit(agent_env, seeded)
    real = workflow.runtime._registry._handlers["workflow_check_sources"]
    calls = {"check": 0}

    async def dies_once(call: Any, principal: Any) -> Any:
        calls["check"] += 1
        if calls["check"] == 1:
            raise WorkerKilled()
        return await real(call, principal)

    workflow.runtime._registry._handlers["workflow_check_sources"] = dies_once
    with pytest.raises(WorkerKilled):
        agent_env.execute(run_id, seeded.organization_id)
    agent_env.execute(run_id, seeded.organization_id)
    assert agent_env.run(run_id).status == "completed"
    assert len(workflow.llm.prompts) == 1 and len(workflow.search.questions) == 1


def _fail_at_draft(env: AgentWorkerEnv) -> tuple[Seeded, Workflow, UUID]:
    seeded, workflow = _start(env, answer=TransientLLMServiceError("sk-secret-detail"))
    run_id = _submit(env, seeded)
    env.execute(run_id, seeded.organization_id)
    return seeded, workflow, run_id


def _principal(seeded: Seeded, user_id: UUID | None = None) -> Any:
    from agent_worker_support import principal_for

    principal = principal_for(seeded)
    return principal.model_copy(update={"user_id": str(user_id)}) if user_id else principal


def test_trying_again_continues_at_the_failed_step(
    agent_env: AgentWorkerEnv,  # noqa: F811
) -> None:
    seeded, workflow, run_id = _fail_at_draft(agent_env)
    run = agent_env.run(run_id)
    assert run.status == "failed" and run.error_details_json["code"] == "tool_unavailable"
    assert "sk-secret" not in str(run.error_details_json) + str(run.error_message)
    assert run_retry.can_retry(run, _principal(seeded))

    async def again() -> bool:
        async with agent_env.factory() as session:
            queued = await run_retry.queue_retry(session, run=run)
            await session.commit()
            return queued

    assert run_async(again()) is True
    assert run_async(again()) is False  # already queued
    queued = agent_env.run(run_id)
    assert queued.status == "queued" and queued.error_message is None
    assert queued.completed_at is None and run_retry.retries_of(queued) == 1

    workflow.llm.result = comparison_answer()
    agent_env.execute(run_id, seeded.organization_id, task_id="exec-2")
    assert agent_env.run(run_id).status == "completed"
    assert len(workflow.search.questions) == 1  # the reading step did not run again
    assert [step.sequence for step in agent_env.steps(run_id)] == [0, 1, 2, 3, 4]


def test_what_cannot_be_tried_again(agent_env: AgentWorkerEnv) -> None:  # noqa: F811
    seeded, _, run_id = _fail_at_draft(agent_env)
    run = agent_env.run(run_id)
    me = _principal(seeded)
    assert not run_retry.can_retry(run, _principal(seeded, uuid4()))
    snapshot = dict(run.request_snapshot)
    run.request_snapshot = {**snapshot, "retries": run_retry.MAX_RETRIES}
    assert not run_retry.can_retry(run, me)
    run.request_snapshot = {**snapshot, "request": {"objective": TASK}}
    assert not run_retry.can_retry(run, me)
    run.request_snapshot = snapshot
    run.error_details_json = {"code": "budget_exceeded"}
    assert not run_retry.can_retry(run, me)
    run.error_details_json = {}
    run.status = "completed"
    assert not run_retry.can_retry(run, me)


@pytest.mark.asyncio
async def test_the_api_queues_starts_and_retries_a_workflow_run(
    agent_env: AgentWorkerEnv,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A workflow run goes to the worker even when other runs are executed inline.
    monkeypatch.setattr(settings, "agent_run_execution", "inline")
    seeded = await agent_env.aseed()
    await seed_env(agent_env, seeded)
    workflow = build_workflow(agent_env.factory, answer=TransientLLMServiceError("down"))
    agent_env.use_runtime(workflow.runtime)
    redis = FakeRedis()
    agent_env.redis = redis
    body = {
        "agentic_mode": True,
        "request": {
            "objective": TASK,
            "workflow_type": "policy_comparison",
            "document_ids": [DOC_OLD, DOC_NEW],
        },
    }
    async with api_client(agent_env, redis=redis) as client:
        headers = await headers_for(agent_env, seeded.user_id, seeded.organization_id)
        created = await client.post("/api/v1/agent/runs", headers=headers, json=body)
        assert created.status_code == 201 and created.json()["run"]["status"] == "queued"
        run_id = created.json()["run"]["run_id"]
        url = f"/api/v1/agent/runs/{run_id}"
        detail = (await client.get(url, headers=headers)).json()
        assert detail["status"] == "failed" and detail["can_retry"] is True
        assert detail["workflow_type"] == "policy_comparison"

        # Another member does not see the run; an admin sees it but cannot run it again.
        for role, expected in ((OrganizationRole.member, 404), (OrganizationRole.admin, 409)):
            other, _ = await add_user(agent_env, seeded.organization_id, role)
            other_headers = await headers_for(agent_env, other, seeded.organization_id)
            refused = await client.post(f"{url}/retry", headers=other_headers)
            assert refused.status_code == expected

        workflow.llm.result = comparison_answer()
        retried = await client.post(f"{url}/retry", headers=headers)
        assert retried.status_code == 200 and retried.json()["run"]["status"] == "queued"
        detail = (await client.get(url, headers=headers)).json()
        assert detail["status"] == "completed" and detail["can_retry"] is False
        assert detail["outcome"]["report"]["workflow_type"] == "policy_comparison"
        listed = (await client.get("/api/v1/agent/runs", headers=headers)).json()["runs"]
        assert listed[0]["workflow_type"] == "policy_comparison"
        assert (await client.post(f"{url}/retry", headers=headers)).status_code == 409

    # Only the events of the second attempt are left, so a reader does not stop early.
    entries = await redis.lrange(buffer_key(seeded.organization_id, run_id), 0, -1)
    assert not any(b"agent.run.failed" in _bytes(item) for item in entries)
    async with agent_env.factory() as session:
        actions = (await session.execute(select(AuditLog.action))).scalars().all()
    assert actions.count("agent.run.retry") == 1


def _bytes(value: Any) -> bytes:
    return value if isinstance(value, bytes) else str(value).encode()


@pytest.mark.asyncio
async def test_a_broken_event_store_does_not_stop_a_retry() -> None:
    class _Broken:
        async def delete(self, *_: Any) -> None:
            raise ConnectionError("down")

    await run_retry.forget_events(_Broken(), organization_id=uuid4(), run_id=uuid4())
    await run_retry.forget_events(None, organization_id=uuid4(), run_id=uuid4())


def test_a_stored_run_without_a_request_is_no_workflow() -> None:
    assert run_retry.workflow_type_of(AgentRun(request_snapshot=None)) is None
    assert run_retry.retries_of(AgentRun(request_snapshot=None)) == 0


@pytest.mark.asyncio
async def test_suggested_documents(
    agent_env: AgentWorkerEnv,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.interfaces.http import agent_workflow_runs as api

    seeded = await agent_env.aseed()
    await seed_env(agent_env, seeded)
    workflow = build_workflow(agent_env.factory, answer=comparison_answer())
    monkeypatch.setattr(api.document_search, "retrieval", workflow.search)
    monkeypatch.setattr(api.db_session_module, "SessionLocal", agent_env.factory)
    url = "/api/v1/agent/workflows/documents"
    async with api_client(agent_env) as client:
        assert (await client.post(url, json={"question": TASK})).status_code == 401
        headers = await headers_for(agent_env, seeded.user_id, seeded.organization_id)
        found = await client.post(url, headers=headers, json={"question": f" {TASK} "})
        assert found.status_code == 200
        documents = found.json()["documents"]
        assert [item["document_id"] for item in documents] == [DOC_OLD, DOC_NEW]
        assert documents[0]["filename"] == "Policy.pdf" and documents[0]["file_type"] == "pdf"
        assert all(item["suggested"] for item in documents)
        assert workflow.search.questions == [TASK]
        blank = await client.post(url, headers=headers, json={"question": "a    "})
        assert blank.status_code == 422

        # Another organization gets nothing of this one.
        other, _ = await add_user(agent_env, seeded.other_organization_id, OrganizationRole.owner)
        other_headers = await headers_for(agent_env, other, seeded.other_organization_id)
        empty = await client.post(url, headers=other_headers, json={"question": TASK})
        assert empty.json() == {"documents": []}

        monkeypatch.setattr(settings, "feature_enable_agents", False)
        assert (await client.post(url, headers=headers, json={"question": TASK})).status_code == 404
