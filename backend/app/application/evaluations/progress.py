"""The ``evaluation.run`` realtime event (R18-09): ids, a status and two counts, throttled.

A hint only: the browser refetches the run over the API, which checks access again.
"""

from __future__ import annotations

from collections import OrderedDict
from time import monotonic
from uuid import UUID

from app.application.realtime.publisher import publish_now
from app.core.config import settings
from app.domains.realtime.events import EVALUATION_RUN, Audience, RealtimeEvent

_TRACKED_RUNS = 256
_last: OrderedDict[UUID, float] = OrderedDict()


def progress_due(run_id: UUID) -> bool:
    """True at most once per interval and run in this process (and marks it sent)."""
    now = monotonic()
    previous = _last.get(run_id)
    if (
        previous is not None
        and now - previous < settings.evaluation_progress_event_interval_seconds
    ):
        return False
    _last[run_id] = now
    _last.move_to_end(run_id)
    while len(_last) > _TRACKED_RUNS:
        _last.popitem(last=False)
    return True


async def publish_run(
    organization_id: UUID,
    run_id: UUID,
    *,
    status: str,
    items_done: int | None = None,
    items_total: int | None = None,
) -> None:
    """Publish now; never raises."""
    payload = {"run_id": str(run_id), "status": status}
    if items_done is not None and items_total is not None:
        payload.update(items_done=str(items_done), items_total=str(items_total))
    await publish_now(
        RealtimeEvent.build(
            EVALUATION_RUN,
            organization_id=organization_id,
            payload=payload,
            audience=Audience.of(all_members=True),
        )
    )
