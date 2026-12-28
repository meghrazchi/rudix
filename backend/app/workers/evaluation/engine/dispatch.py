"""Enqueue the next delivery of ``evaluations.run`` (R18-02).

The same task and arguments as the API enqueue, so a run is always driven by the entry point
``evaluations.run``; the engine only decides what one delivery does.
"""

from __future__ import annotations

import asyncio

from app.workers.evaluation import facade


async def enqueue_run(
    run_id: str,
    *,
    organization_id: str | None,
    user_id: str | None,
    request_id: str | None,
    countdown: int | None = None,
) -> None:
    task = facade().run_evaluation
    await asyncio.to_thread(
        task.apply_async,
        args=[run_id],
        kwargs={"organization_id": organization_id, "user_id": user_id, "request_id": request_id},
        countdown=countdown,
    )
