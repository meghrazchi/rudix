"""Reads knowledge bases with their user criteria, and resolves who can read them."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

from app.domains.connectors.providers.servicenow.access import (
    CRITERIA_FIELDS,
    Criterion,
    KnowledgeBase,
    in_global_domain,
    knowledge_base_rule,
    parse_criterion,
)
from app.domains.connectors.providers.servicenow.client import ServiceNowClient
from app.domains.connectors.providers.servicenow.query import SYS_ID, one_of, value_of
from app.domains.connectors.providers.servicenow.walker import ReadResult, read_all, read_by_ids
from app.domains.connectors.services.provider_adapter import ConnectorPermissionError

BASE_TABLE = "kb_knowledge_base"
CAN_READ_TABLE = "kb_uc_can_read_mtom"
CANNOT_READ_TABLE = "kb_uc_cannot_read_mtom"
CRITERIA_TABLE = "user_criteria"
_BASE = "kb_knowledge_base"
_CRITERION = "user_criteria"


@dataclass(frozen=True)
class Knowledge:
    bases: dict[str, KnowledgeBase] = field(default_factory=dict)
    criteria: dict[str, Criterion | None] = field(default_factory=dict)

    def fingerprint(self) -> list[list[object]]:
        """Changes when articles of a base need a new look although they did not change."""
        return [
            [base.sys_id, base.active, base.rule is not None]
            for _, base in sorted(self.bases.items())
        ]


async def read_criteria(
    client: ServiceNowClient, ids: Iterable[str]
) -> dict[str, Criterion | None]:
    """The criteria that could be read; a missing one counts as not usable."""
    usable = [key for key in ids if SYS_ID.fullmatch(key)]
    result = await read_by_ids(client, CRITERIA_TABLE, "sys_id", usable, CRITERIA_FIELDS)
    return {value_of(row, "sys_id") or "": parse_criterion(row) for row in result.rows}


async def load_knowledge(
    client: ServiceNowClient, base_ids: Sequence[str], *, closed_when_refused: bool
) -> Knowledge:
    """The chosen bases, or all. Refused rules close the bases, or raise when asked to."""
    try:
        chosen = [one_of("sys_id", base_ids)] if base_ids else []
        bases = await read_all(client, BASE_TABLE, chosen, ("active", "sys_domain", "kb_version"))
        linked = [one_of(_BASE, base_ids)] if base_ids else []
        can = await read_all(client, CAN_READ_TABLE, linked, (_BASE, _CRITERION))
        cannot = await read_all(client, CANNOT_READ_TABLE, linked, (_BASE, _CRITERION))
        can_ids, cannot_ids = _by_base(can), _by_base(cannot)
        used = {key for part in (can_ids, cannot_ids) for ids in part.values() for key in ids}
        criteria = await read_criteria(client, used)
    except ConnectorPermissionError:
        if closed_when_refused:
            return Knowledge()
        raise
    # A "cannot read" link that is hidden, or whose base is hidden, may belong to any base.
    all_links = cannot.complete and "" not in cannot_ids
    found: dict[str, KnowledgeBase] = {}
    for row in bases.rows:
        key = value_of(row, "sys_id") or ""
        # Version 2 bases use roles instead of user criteria.
        usable = all_links and in_global_domain(row) and value_of(row, "kb_version") != "2"
        rule = knowledge_base_rule(can_ids[key], cannot_ids[key], criteria) if usable else None
        found[key] = KnowledgeBase(key, value_of(row, "active") != "false", rule)
    return Knowledge(found, criteria)


def _by_base(links: ReadResult) -> defaultdict[str, list[str]]:
    """Criteria ids per base; an unreadable link stays as an empty id, which is not usable."""
    grouped: defaultdict[str, list[str]] = defaultdict(list)
    for row in links.rows:
        grouped[value_of(row, _BASE) or ""].append(value_of(row, _CRITERION) or "")
    return grouped
