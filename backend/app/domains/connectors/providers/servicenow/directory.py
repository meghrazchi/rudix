"""Finds the people behind users, groups, roles, and user criteria."""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from app.domains.connectors.providers.servicenow.access import Criteria, Criterion, ReadRule
from app.domains.connectors.providers.servicenow.client import ServiceNowClient
from app.domains.connectors.providers.servicenow.query import SYS_ID, value_of
from app.domains.connectors.providers.servicenow.walker import read_by_ids
from app.domains.connectors.schemas.access import AccessPrincipal
from app.domains.connectors.services.provider_adapter import ConnectorContentError

# Criteria list -> table, field to match, and the prefix of the person's fields.
_SOURCES: dict[str, tuple[str, str, str]] = {
    "user": ("sys_user", "sys_id", ""),
    "group": ("sys_user_grmember", "group", "user"),
    "role": ("sys_user_has_role", "role", "user"),
    "role_name": ("sys_user_has_role", "role.name", "user"),
    "company": ("sys_user", "company", ""),
    "department": ("sys_user", "department", ""),
    "location": ("sys_user", "location", ""),
}

People = dict[str, AccessPrincipal]


class NotProvableError(ConnectorContentError):
    """The people of a "cannot read" rule are not all known, so nobody can be let in."""


class Directory:
    """Lookups of one adapter call, each done once."""

    def __init__(self, client: ServiceNowClient) -> None:
        self._client = client
        # (kind, ids) -> active people, ids of everybody, and whether that is all of them.
        self._found: dict[tuple[str, tuple[str, ...]], tuple[People, set[str], bool]] = {}

    async def _look_up(self, kind: str, ids: Iterable[str]) -> tuple[People, set[str], bool]:
        key = (kind, tuple(sorted(set(ids))))
        if key not in self._found:
            self._found[key] = await self._read(*key)
        return self._found[key]

    async def _read(self, kind: str, ids: Sequence[str]) -> tuple[People, set[str], bool]:
        table, match, prefix = _SOURCES[kind]
        id_field = prefix or "sys_id"
        dot = f"{prefix}." if prefix else ""
        active_field, email_field = f"{dot}active", f"{dot}email"
        # Only role grants have a state; a requested role does not open anything yet.
        state = ("state",) if table == "sys_user_has_role" else ()
        result = await read_by_ids(
            self._client, table, match, ids, (id_field, active_field, email_field, *state)
        )
        people: People = {}
        everybody: set[str] = set()
        complete = result.complete
        for row in result.rows:
            person = value_of(row, id_field) or ""
            if SYS_ID.fullmatch(person) is None:
                complete = False
                continue
            everybody.add(person)
            granted = not state or (value_of(row, "state") or "active") == "active"
            if granted and value_of(row, active_field) == "true":
                email = value_of(row, email_field)
                trusted = self._client.settings.trust_user_emails
                people[person] = AccessPrincipal.user(person, email if trusted else None)
        return people, everybody, complete

    async def active_users(self, ids: Iterable[str]) -> People:
        return (await self._look_up("user", ids))[0]

    async def with_role_names(self, names: Iterable[str]) -> People:
        """Active people who hold one of the roles, directly or through a group."""
        return (await self._look_up("role_name", names))[0]

    async def _matching(self, criterion: Criterion) -> People:
        """People who surely match; a hidden person is only missing."""
        found = [(await self._look_up(kind, ids))[0] for kind, ids in criterion.lists.items()]
        if criterion.match_all:
            return {
                key: person for key, person in found[0].items() if all(key in one for one in found)
            }
        return {key: person for one in found for key, person in one.items()}

    async def _excluded(self, criterion: Criterion) -> set[str]:
        """Everybody who may match, counting an inactive criterion too."""
        found = [await self._look_up(kind, ids) for kind, ids in criterion.lists.items()]
        if not all(complete for _, _, complete in found):
            raise NotProvableError("ServiceNow hides members of a 'cannot read' criterion")
        sets = [everybody for _, everybody, _ in found]
        return set.intersection(*sets) if criterion.match_all else set.union(*sets)

    async def apply(self, rule: ReadRule, criteria: Criteria, start: People | None) -> People:
        """The people the rule lets in, out of ``start`` (None: anybody)."""
        allowed = start
        if rule.can:
            matching: People = {}
            for key in rule.can:
                criterion = criteria.get(key)
                if criterion is not None and criterion.active:
                    matching.update(await self._matching(criterion))
            allowed = _both(allowed, matching)
        if rule.roles:
            allowed = _both(allowed, await self.with_role_names(rule.roles))
        allowed = dict(allowed or {})
        for key in rule.cannot:
            criterion = criteria.get(key)
            if criterion is None:
                raise NotProvableError("ServiceNow has a 'cannot read' rule that is not readable")
            for person in await self._excluded(criterion):
                allowed.pop(person, None)
        return allowed


def _both(first: People | None, second: People) -> People:
    if first is None:
        return second
    return {key: person for key, person in first.items() if key in second}
