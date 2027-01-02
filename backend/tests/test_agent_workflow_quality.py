"""Quality of the reports of every kind of task, with fixed model answers.

The answers in ``recorded_answers.json`` were written by hand in the format a model returns;
no provider is called. Every one holds correct statements and at least one that no document
supports. The tests run the real prompt, parser, source check, and report, and so show what
Rudix does with an answer: correct statements keep the right source, others do not reach the
report. They do not show how good the answers of a real model are; for that, run an
evaluation set against a configured model.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid5

import pytest
from agent_tool_loop_support import seed_cited_chunk
from agent_worker_support import (  # noqa: F401
    AgentWorkerEnv,
    agent_env,
    run_async,
)
from agent_workflow_support import allow_text_search, build_workflow, candidate, comparison_answer
from chat_golden_providers import RecordingChatProvider, context_blocks

from app.domains.agents.services.workflows.definitions import WORKFLOWS
from app.domains.chat.services.llm_service import LLMService
from app.domains.chat.services.token_count import count_tokens

SCENARIOS: dict[str, dict[str, Any]] = json.loads(
    (Path(__file__).parent / "fixtures/agent_workflows/recorded_answers.json").read_text("utf-8")
)
# Instructions and answer format around the passages. A change that adds to every task has to
# raise this number on purpose.
MAX_OVERHEAD_TOKENS = 1000
_KEY_RE = re.compile(r"\[\[([a-z]+)1\]\] for the first block")


def _id(kind: str, number: int, what: str) -> str:
    return str(uuid5(NAMESPACE_URL, f"rudix-test:{kind}:{number}:{what}"))


def _respond(text: str) -> Callable[[str], str]:
    def respond(prompt: str) -> str:
        found = _KEY_RE.search(prompt)
        assert found is not None, "the prompt does not ask for source markers"
        return json.dumps(
            {
                "answer": re.sub(r"\{(\d+)\}", rf"[[{found.group(1)}\1]]", text),
                "not_found": False,
                "citations": [
                    {"document_id": block["document_id"], "chunk_id": block["chunk_id"]}
                    for block in context_blocks(prompt)
                ],
            }
        )

    return respond


def _run(env: AgentWorkerEnv, kind: str) -> tuple[dict[str, Any], RecordingChatProvider]:
    scenario = SCENARIOS[kind]
    provider = RecordingChatProvider(responders={"answer": _respond(scenario["answer"])})
    texts = scenario["documents"]
    documents = [_id(kind, number, "document") for number in range(len(texts))]
    chunks = [_id(kind, number, "chunk") for number in range(len(texts))]
    seeded = env.seed()

    async def seed() -> None:
        async with env.factory() as session:
            for document_id, chunk_id, text in zip(documents, chunks, texts, strict=True):
                await seed_cited_chunk(
                    session,
                    organization_id=seeded.organization_id,
                    user_id=seeded.user_id,
                    document_id=document_id,
                    chunk_id=chunk_id,
                    text=text,
                )
            await session.commit()

    allow_text_search(env)
    run_async(seed())
    workflow = build_workflow(
        env.factory,
        answer=comparison_answer(),
        llm_service=LLMService(provider=provider),
        hits={
            document_id: [candidate(document_id, chunk_id, 0.9 - number / 100)]
            for number, (document_id, chunk_id) in enumerate(zip(documents, chunks, strict=True))
        },
    )
    env.use_runtime(workflow.runtime)
    run_id: UUID = env.submit(
        seeded, objective=scenario["task"], workflow_type=kind, document_ids=documents
    )
    env.execute(run_id, seeded.organization_id)
    run = env.run(run_id)
    assert run.status == "completed", run.error_details_json
    return run.outcome_json, provider


def test_every_kind_of_task_is_checked() -> None:
    assert set(SCENARIOS) == set(WORKFLOWS)


@pytest.mark.parametrize("kind", sorted(SCENARIOS))
def test_correct_statements_keep_their_source_and_others_are_left_out(
    agent_env: AgentWorkerEnv,  # noqa: F811
    kind: str,
) -> None:
    scenario = SCENARIOS[kind]
    outcome, provider = _run(agent_env, kind)
    report = outcome["report"]
    sections = {section["key"]: section for section in report["sections"]}
    assert [*sections] == [section.key for section in WORKFLOWS[kind].sections]

    for key, text, numbers in scenario["facts"]:
        body = sections[key]["body"]
        assert text in body, f"{kind}/{key} lost: {text}"
        position = body.index(text)
        linked = [
            outcome["citations"][number - 1]["document_id"]
            for source in sections[key]["sentence_sources"]
            if source["start"] <= position < source["end"]
            for number in source["citation_numbers"]
        ]
        assert linked == [_id(kind, number, "document") for number in numbers]

    everything = str(report) + str(outcome["answer"])
    for text in scenario["absent"]:
        assert text not in everything, f"{kind} kept: {text}"
    assert "[[" not in everything
    assert [key for key, item in sections.items() if item["not_found"]] == scenario["not_found"]
    assert report["removed"] == scenario["removed"]

    # One model call for the whole report, whatever its number of sections.
    assert [name for name, _ in provider.calls] == ["answer"]


@pytest.mark.parametrize("kind", sorted(SCENARIOS))
def test_the_prompt_stays_small(
    agent_env: AgentWorkerEnv,  # noqa: F811
    kind: str,
) -> None:
    _, provider = _run(agent_env, kind)
    request = provider.calls[0][1]
    sent = count_tokens(request.prompt) + count_tokens(request.system_message or "")
    passages = sum(count_tokens(text) for text in SCENARIOS[kind]["documents"])
    assert sent - passages <= MAX_OVERHEAD_TOKENS, sent - passages
