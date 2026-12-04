"""Usage rows outside the chat pipeline record which key paid (1.1.0, R11-10).

Ingestion ``document.embedding`` rows, agent tool and run rows, and vector reindex rows are
written inside a usage ledger (or from the sources an embed batch part kept), so
``credential_source`` and ``cached_input_tokens`` are set after routed model calls.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from ingestion_golden_support import (
    IngestionEnv,
    ingestion_env,  # noqa: F401  (fixture)
)
from sqlalchemy import select
from test_agent_tool_executor_cov2 import _call, _executor, _principal, _spec

from app.core.llm_call_context import (
    combined_credential_source,
    current_llm_scope,
    current_usage_ledger,
    llm_usage_ledger,
)
from app.domains.admin.repositories.usage import UsageRepository
from app.domains.agents.services import runtime as runtime_module
from app.domains.agents.services.runtime import AgentRuntime
from app.models.usage import UsageEvent
from app.workers import document_tasks
from app.workers.ingestion.stages.embed_generations import sum_generation_writes
from app.workers.ingestion.stages.embed_summary import ledger_fields, merge_ledger_fields


def _record(source: str, cached: int = 0) -> None:
    """What a routed provider's traced call does to the open ledger."""
    ledger = current_usage_ledger()
    assert ledger is not None
    ledger.record(source, cached)


# --- helpers --------------------------------------------------------------------------------


def test_combined_source_and_part_fields() -> None:
    assert combined_credential_source([]) is None
    assert combined_credential_source(["platform", "platform"]) == "platform"
    assert combined_credential_source(["platform", "organization"]) == "mixed"
    with llm_usage_ledger() as ledger:
        _record("organization", 3)
        _record("organization", 2)
    assert ledger_fields(ledger) == {
        "credential_sources": ["organization"],
        "cached_input_tokens": 5,
    }


def test_merge_of_parts() -> None:
    org = {"credential_sources": ["organization"], "cached_input_tokens": 2}
    platform = {"credential_sources": ["platform"], "cached_input_tokens": 1}
    # A part written before 1.1.0 (or a fully reused batch) has no sources.
    legacy: dict[str, Any] = {}
    assert merge_ledger_fields([org, legacy]) == {
        "credential_source": "organization",
        "cached_input_tokens": 2,
    }
    assert merge_ledger_fields([org, platform]) == {
        "credential_source": "mixed",
        "cached_input_tokens": 3,
    }
    assert merge_ledger_fields([legacy]) == {
        "credential_source": None,
        "cached_input_tokens": None,
    }


def test_dual_write_totals_keep_the_sources() -> None:
    parts = [
        {
            "generation_writes": {
                "g": {
                    "input_tokens": 1,
                    "total_tokens": 1,
                    "cost": "0.1",
                    "credential_sources": ["organization"],
                    "cached_input_tokens": 0,
                }
            }
        },
        {"generation_writes": {"g": {"input_tokens": 2, "total_tokens": 2, "cost": "0.2"}}},
    ]
    assert sum_generation_writes(parts) == {
        "g": {
            "input_tokens": 3,
            "total_tokens": 3,
            "cost": "0.3",
            "credential_source": "organization",
            "cached_input_tokens": 0,
        }
    }


# --- ingestion ------------------------------------------------------------------------------


def test_ingestion_embedding_row_records_the_key_source(
    ingestion_env: IngestionEnv,  # noqa: F811
) -> None:
    env = ingestion_env
    env.fakes.embeddings.before_call = lambda _batch: _record("organization", 4)
    env.set_content(b"Annual leave policy. Employees receive twenty days of paid leave.")
    seeded = env.seed()
    env.run_task(
        document_tasks.process_document,
        seeded.document_id,
        task_id="task-ledger",
        organization_id=str(seeded.organization_id),
        user_id=str(seeded.user_id),
    )

    async def _rows() -> list[UsageEvent]:
        async with env.factory() as session:
            result = await session.execute(
                select(UsageEvent).where(
                    UsageEvent.organization_id == seeded.organization_id,
                    UsageEvent.event_type == "document.embedding",
                )
            )
            return list(result.scalars())

    [row] = env.run_async(_rows())
    batches = len(env.fakes.embeddings.batches)
    assert batches >= 1
    assert (row.credential_source, row.cached_input_tokens) == ("organization", 4 * batches)


# --- agents ---------------------------------------------------------------------------------


class _Session:
    def __init__(self) -> None:
        self.added: list[Any] = []

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    async def flush(self) -> None:
        return None

    async def refresh(self, obj: Any) -> None:
        return None


@pytest.mark.asyncio
async def test_agent_tool_row_records_the_key_source() -> None:
    spec = _spec()

    tasks: list[str | None] = []

    async def handler(call: Any, principal: Any) -> dict[str, Any]:
        tasks.append(current_llm_scope().task_type)
        _record("platform", 1)
        return {"answer": "x"}

    executor, _, _, _ = _executor(spec, handler)
    executor._usage_repository = UsageRepository()
    session = _Session()
    result = await executor.execute(
        session=session,  # type: ignore[arg-type]
        call=_call(spec),
        principal=_principal(),
    )
    assert result.success is True
    assert tasks == ["agent_tool"]
    [row] = [obj for obj in session.added if isinstance(obj, UsageEvent)]
    assert (row.event_type, row.credential_source, row.cached_input_tokens) == (
        "agent.tool_call",
        "platform",
        1,
    )
    # The ledger closes with the call.
    assert current_usage_ledger() is None


@pytest.mark.asyncio
async def test_agent_runs_collect_their_calls_for_the_run_row(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user_id = uuid4()
    seen: list[tuple[str | None, str | None]] = []

    def _observe() -> None:
        ledger = current_usage_ledger()
        assert ledger is not None
        _record("organization")
        seen.append((current_llm_scope().user_id, ledger.credential_source))

    async def start_run(rt: Any, args: Any) -> str:
        _observe()
        return "inline"

    async def prepare(rt: Any, **_: Any) -> Any:
        return SimpleNamespace(
            new_context=lambda: SimpleNamespace(mode=SimpleNamespace(value="m")),
            prompt_template_version_id=None,
            budget=SimpleNamespace(max_steps=1),
            observations=lambda *a: {},
        )

    async def emit_result(events: Any, result: Any) -> None:
        return None

    class _Repo:
        async def create_agent_run(self, session: Any, **_: Any) -> Any:
            return SimpleNamespace(id=uuid4())

    monkeypatch.setattr(runtime_module, "start_run", start_run)
    monkeypatch.setattr(runtime_module, "prepare", prepare)
    monkeypatch.setattr(runtime_module, "budget_payload", lambda budget: {})
    monkeypatch.setattr(runtime_module, "emit_result", emit_result)
    rt = AgentRuntime(registry=runtime_module.ToolRegistry(), repository=_Repo())  # type: ignore[arg-type]
    principal = SimpleNamespace(user_id=str(user_id), organization_id=str(uuid4()))
    monkeypatch.setattr(rt, "_organization_uuid", lambda p: UUID(p.organization_id))
    monkeypatch.setattr(rt, "_user_uuid", lambda p: UUID(p.user_id))
    request = SimpleNamespace(objective="o")
    assert (
        await rt.execute(session=object(), principal=principal, request=request)  # type: ignore[arg-type]
        == "inline"
    )

    async def queued(**_: Any) -> str:
        _observe()
        return "queued"

    monkeypatch.setattr(rt, "_execute_queued", queued)
    run = SimpleNamespace(user_id=user_id)
    result = await rt.execute_queued(
        session=object(),  # type: ignore[arg-type]
        principal=principal,  # type: ignore[arg-type]
        run=run,  # type: ignore[arg-type]
        request=request,  # type: ignore[arg-type]
        request_id=None,
        checkpoint=lambda: None,  # type: ignore[arg-type,return-value]
        events=object(),  # type: ignore[arg-type]
    )
    assert result == "queued"
    assert seen == [(str(user_id), "organization")] * 2
    assert current_usage_ledger() is None
