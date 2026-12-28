from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError

from app.application.evaluations import run_creation
from app.application.evaluations import workflows as wf
from app.application.evaluations.run_options import RunOptions
from app.core.config import settings
from app.domains.evaluations.schemas.evaluations import RunEvaluationRequest
from app.domains.prompt_templates.services.rendering import PromptTemplateValidationError

ORG, USER = uuid4(), uuid4()


class Harness:
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.run = SimpleNamespace(id=uuid4())
        self.session = MagicMock()
        self.session.commit = AsyncMock()
        self.session.flush = AsyncMock()
        self.session.refresh = AsyncMock()
        self.session.rollback = AsyncMock()
        self.repo = MagicMock()
        self.repo.get_evaluation_set = AsyncMock(return_value=SimpleNamespace(id=uuid4()))
        self.repo.count_active_runs_for_set = AsyncMock(return_value=0)
        self.repo.create_evaluation_run = AsyncMock(return_value=self.run)
        self.repo.update_evaluation_run_status = AsyncMock()
        self.audit = MagicMock()
        self.audit.record = AsyncMock(return_value=True)
        self.plan = MagicMock()
        self.plan.ensure_within_limit = AsyncMock()
        self.plan.record_usage = AsyncMock()
        self.profiles = MagicMock()
        self.profiles.resolve_profile_target_for_evaluation = AsyncMock(
            return_value={
                "chunking_profile_id": "p1",
                "chunking_profile_config": {"size": 1},
                "chunking_strategy": "fixed",
                "profile_version": 2,
            }
        )
        self.prompts = MagicMock()
        self.prompts.resolve_active_version = AsyncMock(
            return_value=SimpleNamespace(version_number=3, id=uuid4())
        )
        self.enqueue = AsyncMock(return_value=SimpleNamespace(id="task-1"))
        monkeypatch.setattr(wf, "_chunking_profile_service", self.profiles)
        monkeypatch.setattr(wf, "_prompt_template_service", self.prompts)
        monkeypatch.setattr(wf, "ensure_document_ids_access", AsyncMock(return_value=[uuid4()]))
        monkeypatch.setattr(run_creation, "enqueue", self.enqueue)
        monkeypatch.setattr(
            wf,
            "resolve_run_options",
            AsyncMock(return_value=RunOptions(False, {}, None)),
        )
        monkeypatch.setattr(settings, "evaluation_prevent_duplicate_active_runs", True)

    async def trigger(self, payload: RunEvaluationRequest) -> Any:
        return await wf.trigger_evaluation_workflow(
            request_id="req-1",
            payload=payload,
            principal=MagicMock(),
            organization_id=ORG,
            user_id=USER,
            db_session=self.session,
            evaluation_repository=self.repo,
            audit_log_service=self.audit,
            plan_enforcement_service=self.plan,
            run_evaluation_task=object(),
        )


def request(set_id: str | None = None, **config: Any) -> RunEvaluationRequest:
    return RunEvaluationRequest(
        evaluation_set_id=set_id or str(uuid4()),
        config=config,  # type: ignore[arg-type]
    )


@pytest.mark.asyncio
async def test_safe_commit_audit_only() -> None:
    session = MagicMock()
    session.commit = AsyncMock()
    session.rollback = AsyncMock()
    await run_creation._safe_commit_audit_only(session, wrote_audit=False)
    session.commit.assert_not_awaited()
    await run_creation._safe_commit_audit_only(session, wrote_audit=True)
    session.commit.assert_awaited_once()
    session.commit.side_effect = RuntimeError("db gone")
    await run_creation._safe_commit_audit_only(session, wrote_audit=True)
    session.rollback.assert_awaited_once()


@pytest.mark.asyncio
async def test_unknown_or_malformed_set_is_404(monkeypatch: pytest.MonkeyPatch) -> None:
    h = Harness(monkeypatch)
    with pytest.raises(HTTPException) as bad_id:
        await h.trigger(request("not-a-uuid"))
    assert bad_id.value.status_code == 404
    h.repo.get_evaluation_set.return_value = None
    with pytest.raises(HTTPException) as missing:
        await h.trigger(request())
    assert missing.value.status_code == 404
    assert missing.value.detail == "Evaluation set not found"
    # The lookup is scoped to the caller's organisation.
    assert h.repo.get_evaluation_set.await_args.kwargs["organization_id"] == ORG
    h.repo.create_evaluation_run.assert_not_awaited()


@pytest.mark.asyncio
async def test_duplicate_active_run_is_409_and_toggle_skips_check(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    h = Harness(monkeypatch)
    h.repo.count_active_runs_for_set.return_value = 1
    with pytest.raises(HTTPException) as conflict:
        await h.trigger(request())
    assert conflict.value.status_code == 409
    monkeypatch.setattr(settings, "evaluation_prevent_duplicate_active_runs", False)
    out = await h.trigger(request())
    assert out.status == "queued"


@pytest.mark.asyncio
async def test_missing_prompt_template_is_503(monkeypatch: pytest.MonkeyPatch) -> None:
    h = Harness(monkeypatch)
    h.prompts.resolve_active_version.side_effect = PromptTemplateValidationError("broken")
    with pytest.raises(HTTPException) as unavailable:
        await h.trigger(request())
    assert unavailable.value.status_code == 503
    assert unavailable.value.detail == "Answer prompt template is unavailable"


@pytest.mark.asyncio
async def test_single_inline_profile_is_flattened_into_config(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    h = Harness(monkeypatch)
    out = await h.trigger(
        request(run_name="Run", chunking_profile_config={"strategy": "token_fixed"}, top_k=7)
    )
    assert out.evaluation_run_id == str(h.run.id)
    config = h.repo.create_evaluation_run.await_args.kwargs["config"]
    assert config["top_k"] == 7
    assert config["chunking_strategy"] == "fixed" and config["profile_version"] == 2
    assert config["prompt_template"]["version_number"] == 3
    assert config["regression_thresholds"] is None
    h.plan.record_usage.assert_awaited_once()
    h.enqueue.assert_awaited_once()
    actions = [call.kwargs["action"] for call in h.audit.record.await_args_list]
    assert actions == ["evaluation.run.requested", "evaluation.run.queued"]


@pytest.mark.asyncio
async def test_comparison_targets_are_not_flattened(monkeypatch: pytest.MonkeyPatch) -> None:
    h = Harness(monkeypatch)
    targets = [
        {"label": "A", "chunking_profile_id": str(uuid4())},
        {"label": "B", "chunking_profile_id": str(uuid4())},
    ]
    await h.trigger(request(comparison_targets=targets))
    assert h.profiles.resolve_profile_target_for_evaluation.await_count == 2
    config = h.repo.create_evaluation_run.await_args.kwargs["config"]
    assert len(config["comparison_targets"]) == 2
    assert "chunking_strategy" not in config


@pytest.mark.asyncio
async def test_enqueue_failure_marks_run_failed_and_returns_503(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    h = Harness(monkeypatch)
    h.enqueue.side_effect = ConnectionError("broker down")
    with pytest.raises(HTTPException) as failure:
        await h.trigger(request())
    assert failure.value.status_code == 503
    assert failure.value.detail == "Evaluation run could not be queued"
    status_call = h.repo.update_evaluation_run_status.await_args.kwargs
    assert status_call["status"] == "failed" and status_call["mark_completed"] is True
    actions = [call.kwargs["action"] for call in h.audit.record.await_args_list]
    assert actions[-1] == "evaluation.run.enqueue_failed"
    metadata = h.audit.record.await_args_list[-1].kwargs["metadata"]
    assert metadata["error_type"] == "ConnectionError"


@pytest.mark.asyncio
async def test_idempotency_race_answers_the_winner_or_409(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    h = Harness(monkeypatch)
    h.session.flush.side_effect = IntegrityError("insert", {}, Exception("duplicate"))
    winner = object()
    monkeypatch.setattr(wf, "replay_of", AsyncMock(side_effect=[None, winner, None, None]))

    async def keyed(key: str | None) -> Any:
        return await wf.trigger_evaluation_workflow(
            request_id=None,
            payload=request(),
            principal=MagicMock(),
            organization_id=ORG,
            user_id=USER,
            db_session=h.session,
            evaluation_repository=h.repo,
            audit_log_service=h.audit,
            plan_enforcement_service=h.plan,
            run_evaluation_task=object(),
            idempotency_key=key,
        )

    assert await keyed("key-12345") is winner
    with pytest.raises(HTTPException) as lost:
        await keyed("key-12345")
    assert lost.value.status_code == 409
    # Without a key an integrity error is not a replay.
    with pytest.raises(IntegrityError):
        await keyed(None)
