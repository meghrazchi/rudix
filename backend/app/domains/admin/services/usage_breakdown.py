"""Usage per provider and per credential source (1.1.0, R11-10).

Rows from before 1.1.0 (or without model use) have no credential source; they count as
``unknown``. Events without a provider count under ``unknown`` too.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from decimal import Decimal

from app.domains.admin.schemas.admin import UsageBreakdownItemResponse
from app.models.usage import UsageEvent

UNKNOWN = "unknown"


def _breakdown(
    events: Iterable[UsageEvent], key: Callable[[UsageEvent], str | None]
) -> list[UsageBreakdownItemResponse]:
    buckets: dict[str, dict[str, int | Decimal]] = {}
    for event in events:
        name = key(event) or UNKNOWN
        bucket = buckets.setdefault(
            name, {"events": 0, "input": 0, "output": 0, "cached": 0, "cost": Decimal(0)}
        )
        bucket["events"] += 1
        bucket["input"] += event.input_tokens or 0
        bucket["output"] += event.output_tokens or 0
        bucket["cached"] += event.cached_input_tokens or 0
        bucket["cost"] += event.cost_usd or Decimal(0)
    items = [
        UsageBreakdownItemResponse(
            key=name,
            event_count=int(bucket["events"]),
            input_tokens=int(bucket["input"]),
            output_tokens=int(bucket["output"]),
            cached_input_tokens=int(bucket["cached"]),
            estimated_cost_usd=float(bucket["cost"]),
        )
        for name, bucket in buckets.items()
    ]
    items.sort(key=lambda item: (-item.estimated_cost_usd, -item.event_count, item.key))
    return items


def provider_breakdown(events: Iterable[UsageEvent]) -> list[UsageBreakdownItemResponse]:
    return _breakdown(events, lambda event: event.provider_key)


def credential_source_breakdown(events: Iterable[UsageEvent]) -> list[UsageBreakdownItemResponse]:
    return _breakdown(events, lambda event: event.credential_source)
