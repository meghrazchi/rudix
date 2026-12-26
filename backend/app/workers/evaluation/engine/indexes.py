"""The evaluation index of a run lives for the whole run (R18-02).

A chunking-comparison target re-ingests the corpus under a deterministic ``eval-`` index
version. The index is prepared once (recorded in ``engine_state.targets``), kept across time
slices, and removed when the run ends: finalize (including cancel), failure, terminal task
failure and recovery failure. ``purge_eval_index_versions`` stays the safety net for a run
that disappears without any of these.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from app.db.tenant_context import tenant_context_scope
from app.domains.evaluations.repositories.run_control import (
    RunControlRepository,
    engine_state_of,
)
from app.workers.evaluation import facade
from app.workers.evaluation.corpus import _cleanup_target_index_async
from app.workers.evaluation_index_cleanup import is_eval_index_version

_control = RunControlRepository()


async def read_state(org: UUID, run_id: UUID) -> dict[str, Any]:
    async with facade().SessionLocal() as session:
        run = await _control.get(session, organization_id=org, run_id=run_id)
    return engine_state_of(run) if run is not None else {}


async def record_target(org: UUID, run_id: UUID, key: str, value: dict[str, Any]) -> None:
    """Store what is known about one target (index version, corpus stats, prepared)."""
    async with facade().SessionLocal() as session:
        run = await _control.get(session, organization_id=org, run_id=run_id, for_update=True)
        if run is None:
            return
        state = engine_state_of(run)
        targets = dict(state.get("targets") or {})
        targets[key] = value
        # A target prepared again has an index again, even if an earlier one was removed.
        cleaned = [k for k in state.get("cleaned") or [] if k != key]
        await _control.merge_config(
            session,
            organization_id=org,
            run_id=run_id,
            patch={},
            state_patch={"targets": targets, "cleaned": cleaned},
        )
        await session.commit()


async def cleanup_run_indexes(
    org: UUID,
    run_id: UUID,
    *,
    user_id: str | None,
    request_id: str | None,
    only_keys: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Remove the eval indexes this run created that are not removed yet. Never raises
    (cleanup must not fail a run); the entries are appended to ``engine_state.cleanups``."""
    state = await read_state(org, run_id)
    document_ids = [UUID(value) for value in state.get("document_ids") or []]
    done = set(state.get("cleaned") or [])
    entries: list[dict[str, Any]] = []
    for key, saved in sorted((state.get("targets") or {}).items()):
        version = saved.get("index_version") if isinstance(saved, dict) else None
        if key in done or not is_eval_index_version(version):
            continue
        if only_keys is not None and key not in only_keys:
            continue
        with tenant_context_scope(org):
            entry = await _cleanup_target_index_async(
                organization_id=org,
                document_ids=document_ids,
                index_version=str(version),
                evaluation_run_id=str(run_id),
                request_id=request_id,
                user_id=user_id,
            )
        entries.append(entry)
        if not entry.get("error"):
            # A failed cleanup stays open, so the next call (or the purge service) retries it.
            done.add(key)
    if entries:
        async with facade().SessionLocal() as session:
            await _control.merge_config(
                session,
                organization_id=org,
                run_id=run_id,
                patch={},
                state_patch={
                    "cleaned": sorted(done),
                    "cleanups": [*(state.get("cleanups") or []), *entries],
                },
            )
            await session.commit()
    return entries
