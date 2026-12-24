"""``summary.judge`` of a finalized run (R18-06): who judged, how often it failed, and
whether this judge was checked against the organization's labels."""

from __future__ import annotations

from typing import Any

from app.domains.evaluations.services.calibration import calibration_status
from app.workers.evaluation import facade
from app.workers.evaluation.engine.agent_summary import Row
from app.workers.evaluation.target import RunContext


async def judge_summary(ctx: RunContext, rows: list[Row]) -> dict[str, Any] | None:
    config = ctx.judge
    if config is None:
        return None
    judged = failed = 0
    for _target, _question, _status, details in rows:
        block = details.get("judge") if isinstance(details, dict) else None
        if not isinstance(block, dict):
            continue
        judged += 1
        if any(metric.get("error") for metric in (block.get("metrics") or {}).values()):
            failed += 1
    async with facade().SessionLocal() as session:
        calibration = await calibration_status(
            session, organization_id=ctx.owner_organization_id, config_digest=config.digest
        )
    return {
        "provider": config.provider,
        "model": config.model,
        "prompt_version": config.prompt_version,
        "config_digest": config.digest,
        "same_model_as_answer": config.same_model_as_answer,
        "items_judged": judged,
        "items_with_judge_error": failed,
        "calibration": calibration,
    }
