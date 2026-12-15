"""Quota limits imported with the organization against what the archive holds (R17-06).

The new organization gets the quota policy from the archive (``org_quota_policy``), merged over
the system defaults like every policy. A hard limit below what the archive brings would block
the organization right after the import, so it is reported as a warning for the operator.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from app.domains.portability.services.import_.sinks import Facts, Issues
from app.domains.quota.services.quota_service import get_effective_limits


def check_quota(facts: Facts, object_bytes: int, issues: Issues) -> None:
    if not facts.quota_limits:
        return
    effective = get_effective_limits(SimpleNamespace(limits=facts.quota_limits[0]))  # type: ignore[arg-type]
    holdings: dict[str, int] = {
        "seats": facts.members,
        "connectors": facts.connections,
        "storage_bytes": object_bytes,
    }
    for quota_type, used in holdings.items():
        limit: Any = effective.get(quota_type, {}).get("hard_limit")
        if isinstance(limit, int) and used > limit:
            issues.add(
                "warning",
                "quota_exceeded",
                f"The imported {quota_type} exceed the hard limit of the imported quota policy.",
                count=used,
            )
