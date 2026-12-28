"""Status page probes (R10-05).

``ops.status_page.probe`` stores one compact result of the GET /ready dependency checks in
Redis under ``rudix:{env}:status:probe:v1``; ``GET /status`` reads it and degrades the mapped
public components. The stored value holds only dependency names, booleans and a Unix
timestamp: no URLs, hosts, or error text. No LLM, email or payment provider is called (the
``openai_config`` readiness entry only inspects settings and is not stored).
"""

from __future__ import annotations

import json
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any, Final

from app.core.config import settings
from app.core.logging import get_logger
from app.core.metrics import set_status_probe_up
from app.domains.admin.schemas.public_status import PublicComponentState
from app.shared.schemas.common import HealthDependency

logger = get_logger("admin.status_probes")

# Readiness dependency name (GET /ready) -> probe dependency name on the status page.
READINESS_TO_PROBE: Final[dict[str, str]] = {
    "postgres": "database",
    "object_storage": "object_storage",
    "rabbitmq": "queue",
    "qdrant": "vector_store",
}
PROBE_DEPENDENCIES: Final[tuple[str, ...]] = tuple(READINESS_TO_PROBE.values())

# Public component key -> probe dependencies it needs. Components not listed (web_app,
# integrations) are never changed by probes.
COMPONENT_DEPENDENCIES: Final[dict[str, tuple[str, ...]]] = {
    "api": ("database",),
    "documents": ("database", "object_storage", "queue", "vector_store"),
    "answering": ("database", "vector_store"),
}

_RANK: Final[dict[str, int]] = {"operational": 0, "unknown": 1, "degraded": 2, "outage": 3}

# Indirection so tests can pin the clock.
clock: Callable[[], float] = time.time

ReadinessCheck = Callable[[], Awaitable[Mapping[str, HealthDependency]]]


@dataclass(frozen=True)
class ProbeResult:
    checked_at: float
    dependencies: dict[str, bool]


def probe_key() -> str:
    return f"rudix:{settings.environment.value}:status:probe:v1"


def serialize(result: ProbeResult) -> str:
    return json.dumps(
        {"checked_at": result.checked_at, "dependencies": result.dependencies},
        separators=(",", ":"),
        sort_keys=True,
    )


def parse(raw: Any) -> ProbeResult | None:
    """Parse a stored value; anything malformed counts as no result."""
    try:
        data = json.loads(raw.decode() if isinstance(raw, bytes) else raw)
        checked_at = float(data["checked_at"])
        deps = {
            str(name): value
            for name, value in data["dependencies"].items()
            if name in PROBE_DEPENDENCIES and isinstance(value, bool)
        }
    except Exception:
        return None
    return ProbeResult(checked_at=checked_at, dependencies=deps)


async def run_probe(check: ReadinessCheck) -> ProbeResult:
    """Run the readiness checks and map them to the probe dependencies."""
    dependencies = await check()
    mapped = {
        probe: bool(dependencies[ready].ok)
        for ready, probe in READINESS_TO_PROBE.items()
        if ready in dependencies
    }
    for name, ok in mapped.items():
        set_status_probe_up(name, ok)
    return ProbeResult(checked_at=clock(), dependencies=mapped)


async def store_result(redis: Any, result: ProbeResult) -> None:
    await redis.set(probe_key(), serialize(result), ex=settings.status_page_probe_stale_seconds)


async def load_fresh_result(redis: Any | None) -> ProbeResult | None:
    """The stored result when probes are enabled and it is younger than the stale window."""
    if not settings.status_page_probes_enabled or redis is None:
        return None
    try:
        raw = await redis.get(probe_key())
    except Exception as exc:
        logger.warning("status.probe.read_failed", error=exc.__class__.__name__)
        return None
    if raw is None:
        return None
    result = parse(raw)
    if result is None:
        return None
    age = clock() - result.checked_at
    if age < 0 or age > settings.status_page_probe_stale_seconds:
        return None
    return result


def probe_component_state(
    component_key: str, result: ProbeResult | None
) -> PublicComponentState | None:
    """``outage`` when every mapped dependency failed, ``degraded`` when some did, else
    ``operational``; ``None`` when there is no fresh result or the component is unmapped."""
    needed = COMPONENT_DEPENDENCIES.get(component_key)
    if result is None or needed is None:
        return None
    known = [result.dependencies[name] for name in needed if name in result.dependencies]
    if not known:
        return None
    failed = [ok for ok in known if not ok]
    if not failed:
        return "operational"
    return "outage" if len(failed) == len(known) else "degraded"


def worse_state(
    incident_state: PublicComponentState, probe_state: PublicComponentState | None
) -> PublicComponentState:
    """The worse of both; ``maintenance`` from incidents always keeps its precedence."""
    if probe_state is None or incident_state == "maintenance":
        return incident_state
    if _RANK.get(probe_state, 0) > _RANK.get(incident_state, 0):
        return probe_state
    return incident_state
