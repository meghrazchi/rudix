"""The people of the groups used in item access: roles, knowledge bases, single articles.

Membership is worked out again in every run, so changed criteria, groups, and roles take effect
without touching the items. Rules that can no longer be evaluated give a group without people.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date

from app.domains.connectors.providers.servicenow.access import (
    ARTICLE_ACCESS_FIELDS,
    ARTICLE_GROUP,
    KNOWLEDGE_BASE_GROUP,
    ROLE_GROUP,
    KnowledgeBase,
    article_rule,
)
from app.domains.connectors.providers.servicenow.client import ServiceNowClient
from app.domains.connectors.providers.servicenow.directory import (
    Directory,
    NotProvableError,
    People,
)
from app.domains.connectors.providers.servicenow.knowledge import (
    Knowledge,
    load_knowledge,
    read_criteria,
)
from app.domains.connectors.providers.servicenow.normalizer import is_published
from app.domains.connectors.providers.servicenow.query import SYS_ID, Row, value_of
from app.domains.connectors.providers.servicenow.settings import KNOWLEDGE
from app.domains.connectors.providers.servicenow.walker import read_by_ids
from app.domains.connectors.schemas.access import GroupMembers
from app.domains.connectors.services.provider_adapter import ConnectorPermissionError


class _Resolver:
    def __init__(self, client: ServiceNowClient, knowledge: Knowledge) -> None:
        self._client = client
        self._directory = Directory(client)
        self._knowledge = knowledge
        self._bases: dict[str, People] = {}

    async def role(self, name: str) -> People:
        # A role the admin no longer confirms opens nothing.
        if name not in self._client.settings.ticket_reader_roles:
            return {}
        return await self._directory.with_role_names([name])

    async def base(self, base: KnowledgeBase | None) -> People:
        if base is None or not base.active or base.rule is None:
            return {}
        if base.sys_id not in self._bases:
            self._bases[base.sys_id] = await self._directory.apply(
                base.rule, self._knowledge.criteria, None
            )
        return self._bases[base.sys_id]

    async def article(self, row: Row | None, today: date) -> People:
        rule = article_rule(row) if row is not None else None
        if row is None or rule is None or not is_published(row, today):
            return {}
        base = self._knowledge.bases.get(value_of(row, "kb_knowledge_base") or "")
        criteria = await read_criteria(self._client, (*rule.can, *rule.cannot))
        if not rule.is_provable(criteria):
            return {}
        return await self._directory.apply(rule, criteria, await self.base(base))


async def resolve_groups(
    client: ServiceNowClient, group_ids: Sequence[str], today: date
) -> list[GroupMembers]:
    """Members per group. A group is left out when ServiceNow refuses to show what it needs."""
    wanted = [(group_id, *group_id.partition(":")[::2]) for group_id in dict.fromkeys(group_ids)]
    articles = [
        name for _, kind, name in wanted if kind == ARTICLE_GROUP and SYS_ID.fullmatch(name)
    ]
    knowledge: Knowledge | None = Knowledge()
    rows: dict[str, Row] = {}
    if any(kind in (KNOWLEDGE_BASE_GROUP, ARTICLE_GROUP) for _, kind, _ in wanted):
        try:
            knowledge = await load_knowledge(
                client, client.settings.knowledge_base_ids, closed_when_refused=False
            )
            fields = ("kb_knowledge_base", "workflow_state", "valid_to", *ARTICLE_ACCESS_FIELDS)
            found = await read_by_ids(client, KNOWLEDGE, "sys_id", articles, fields)
            rows = {value_of(row, "sys_id") or "": row for row in found.rows}
        except ConnectorPermissionError:
            knowledge = None
    resolver = _Resolver(client, knowledge or Knowledge())
    result: list[GroupMembers] = []
    for group_id, kind, name in wanted:
        try:
            if kind == ROLE_GROUP:
                people = await resolver.role(name)
            elif knowledge is None:
                continue
            elif kind == KNOWLEDGE_BASE_GROUP:
                people = await resolver.base(knowledge.bases.get(name))
            elif kind == ARTICLE_GROUP:
                people = await resolver.article(rows.get(name), today)
            else:
                people = {}
        except NotProvableError:
            people = {}
        except ConnectorPermissionError:
            continue
        members = tuple(people[key] for key in sorted(people))
        result.append(GroupMembers(group_id=group_id, members=members))
    return result
