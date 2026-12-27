"""The part of Linear's published GraphQL schema that a reader needs, and a strict engine for it.

Names, argument names, and types are copied from the schema Linear publishes
(``packages/sdk/src/schema.graphql``) and from its pages about paging, filtering, and limits. A
query with an unknown field, argument, filter, or variable, a mutation, or one that costs more
than Linear allows is refused.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from tests.connector_simulation.wire import check

MAX_COMPLEXITY = 10_000
MAX_FIRST = 250
_LIST = "after before first includeArchived last orderBy"
_NODE = "id createdAt updatedAt archivedAt"


def _type(scalars: str, **objects: str) -> dict[str, str]:
    return {**dict.fromkeys(scalars.split(), ""), **objects}


# Type -> field -> type of the field, empty for a value.
TYPES: dict[str, dict[str, str]] = {
    "Query": _type(
        "",
        issues="IssueConnection",
        projects="ProjectConnection",
        documents="DocumentConnection",
        teams="TeamConnection",
        users="UserConnection",
    ),
    "Issue": _type(
        f"{_NODE} identifier title description url trashed priority priorityLabel dueDate",
        team="Team",
        state="WorkflowState",
        assignee="User",
        project="Project",
        labels="IssueLabelConnection",
        comments="CommentConnection",
    ),
    "Comment": _type(
        f"{_NODE} body editedAt url quotedText",
        user="User",
        botActor="ActorBot",
        externalUser="ExternalUser",
    ),
    "Project": _type(
        f"{_NODE} name description content url trashed health startDate targetDate",
        status="ProjectStatus",
        lead="User",
        teams="TeamConnection",
        projectUpdates="ProjectUpdateConnection",
    ),
    "ProjectUpdate": _type(f"{_NODE} body health url editedAt", user="User", project="Project"),
    "Document": _type(
        f"{_NODE} title content url trashed hiddenAt generalAccess workspaceAccess",
        team="Team",
        project="Project",
        issue="Issue",
    ),
    "Team": _type(f"{_NODE} name key visibility retiredAt", members="UserConnection"),
    "User": _type(f"{_NODE} name displayName email active admin app guest"),
    "WorkflowState": _type(f"{_NODE} name type"),
    "ProjectStatus": _type(f"{_NODE} name type"),
    "IssueLabel": _type(f"{_NODE} name"),
    "ActorBot": _type("id name type subType"),
    "ExternalUser": _type(f"{_NODE} name displayName email"),
    "PageInfo": _type("hasNextPage hasPreviousPage startCursor endCursor"),
}
# Lists that also take a filter, and its type.
FILTERS = {
    ("Query", "issues"): "IssueFilter",
    ("Query", "projects"): "ProjectFilter",
    ("Query", "documents"): "DocumentFilter",
    ("Query", "teams"): "TeamFilter",
    ("Query", "users"): "UserFilter",
    ("Issue", "comments"): "CommentFilter",
}
_DATES = {"createdAt": "DateComparator", "updatedAt": "DateComparator"}
_TEAM = {"id": "IDComparator", "name": "StringComparator", "key": "StringComparator", **_DATES}
INPUTS: dict[str, dict[str, str]] = {
    "IssueFilter": {
        **_DATES,
        "id": "IDComparator",
        "archivedAt": "DateComparator",
        "team": "TeamFilter",
        "comments": "CommentCollectionFilter",
    },
    "ProjectFilter": {
        **_DATES,
        "id": "IDComparator",
        "accessibleTeams": "TeamCollectionFilter",
        "projectUpdates": "ProjectUpdatesCollectionFilter",
    },
    "DocumentFilter": {
        **_DATES,
        "id": "IDComparator",
        "team": "TeamFilter",
        "project": "ProjectFilter",
        "issue": "IssueFilter",
    },
    "TeamFilter": _TEAM,
    "UserFilter": {**_DATES, "id": "IDComparator"},
    "CommentFilter": {**_DATES, "id": "IDComparator"},
    "ProjectUpdatesFilter": {**_DATES, "id": "IDComparator"},
    "TeamCollectionFilter": {"some": "TeamFilter", "every": "TeamFilter"},
    "CommentCollectionFilter": {"some": "CommentFilter", "every": "CommentFilter"},
    "ProjectUpdatesCollectionFilter": {
        "some": "ProjectUpdatesFilter",
        "every": "ProjectUpdatesFilter",
    },
}
_RENAMED = {"accessibleTeams": "teams"}


@dataclass
class Field:
    name: str
    args: dict[str, Any] = field(default_factory=dict)
    fields: list[Field] = field(default_factory=list)


class _Parser:
    """One ``query`` operation without fragments, aliases, or directives."""

    def __init__(self, text: str, variables: dict[str, Any]) -> None:
        self.tokens = re.findall(r'"[^"]*"|\$?\w+|[{}()\[\]:!=]', text)
        rest = re.sub(r'"[^"]*"|\$?\w+|[{}()\[\]:!=]|[\s,]', "", text)
        check(not rest, "characters that are not GraphQL")
        self.variables = variables
        self.declared: dict[str, str] = {}
        self.used: set[str] = set()

    def take(self, expected: str = "") -> str:
        check(self.tokens, "the query ends too early")
        token = self.tokens.pop(0)
        check(not expected or token == expected, f"{token!r} instead of {expected!r}")
        return token

    def parse(self) -> list[Field]:
        check(self.take() == "query", "only queries read; this is something else")
        self.take()  # the name
        if self.tokens[:1] == ["("]:
            self.take()
            while self.tokens[0] != ")":
                name = self.take()[1:]
                self.take(":")
                kind = ""
                while self.tokens[0] != ")" and not self.tokens[0].startswith("$"):
                    kind += self.take()
                self.declared[name] = kind
            self.take()
        check(set(self.variables) <= set(self.declared), "a variable that is not declared")
        for name, kind in self.declared.items():
            check(
                not kind.endswith("!") or self.variables.get(name) is not None, f"{name} is missing"
            )
        found = self.selection()
        check(not self.tokens, "more than one operation")
        check(self.used == set(self.declared), "a declared variable is not used")
        return found

    def selection(self) -> list[Field]:
        self.take("{")
        found = []
        while self.tokens[0] != "}":
            entry = Field(self.take())
            if self.tokens[0] == "(":
                self.take()
                while self.tokens[0] != ")":
                    name = self.take()
                    self.take(":")
                    entry.args[name] = self.value()
                self.take()
            if self.tokens[0] == "{":
                entry.fields = self.selection()
            found.append(entry)
        self.take()
        check(found, "an empty selection")
        return found

    def value(self) -> Any:
        token = self.take()
        if token.startswith("$"):
            check(token[1:] in self.declared, "a variable that is not declared")
            self.used.add(token[1:])
            return self.variables.get(token[1:])
        if token == "{":
            found = {}
            while self.tokens[0] != "}":
                name = self.take()
                self.take(":")
                found[name] = self.value()
            self.take()
            return found
        return {"true": True, "false": False}.get(token, int(token) if token.isdigit() else token)


def parse(text: str, variables: dict[str, Any]) -> list[Field]:
    return _Parser(text, variables).parse()


def complexity(fields: list[Field], type_name: str = "Query") -> float:
    """0.1 a value, 1 an object, and a list multiplies what is in it by ``first`` or 50."""
    total = 0.0
    for entry in fields:
        kind = TYPES[type_name][entry.name]
        if not kind:
            total += 0.1
        elif kind.endswith("Connection"):
            node = kind.removesuffix("Connection")
            for part in entry.fields:
                inner = complexity(part.fields, node if part.name == "nodes" else "PageInfo")
                times = (entry.args.get("first") or 50) if part.name == "nodes" else 1
                total += times * (1 + inner)
        else:
            total += 1 + complexity(entry.fields, kind)
    return total


def _compare(kind: str, wanted: dict[str, Any], value: Any) -> bool:
    names = {"eq", "neq", "in", "nin"}
    if kind == "DateComparator":
        names |= {"gt", "gte", "lt", "lte"}
    if kind == "StringComparator":
        names |= {"contains", "containsIgnoreCase", "startsWith"}
    check(wanted and set(wanted) <= names, f"unknown comparison {sorted(wanted)}")
    if value is None:
        return False
    if kind == "DateComparator":
        value = datetime.fromisoformat(value)
        wanted = {name: datetime.fromisoformat(moment) for name, moment in wanted.items()}
    tests: dict[str, Callable[[Any], bool]] = {
        "eq": lambda other: value == other,
        "neq": lambda other: value != other,
        "in": lambda other: value in other,
        "nin": lambda other: value not in other,
        "gt": lambda other: value > other,
        "gte": lambda other: value >= other,
        "lt": lambda other: value < other,
        "lte": lambda other: value <= other,
        "contains": lambda other: other in value,
        "containsIgnoreCase": lambda other: other.lower() in value.lower(),
        "startsWith": lambda other: value.startswith(other),
    }
    return all(tests[name](other) for name, other in wanted.items())


def matches(kind: str, wanted: dict[str, Any], row: Any) -> bool:
    """Whether ``row`` passes a filter. Every part is looked at, so a bad one is always found."""
    if kind.endswith("CollectionFilter"):
        check(wanted and set(wanted) <= {"some", "every"}, "an unknown filter of a list")
        results = []
        for name, inner in wanted.items():
            hits = [matches(INPUTS[kind][name], inner, entry) for entry in row or []]
            results.append(any(hits) if name == "some" else bool(hits) and all(hits))
        return all(results)
    results = []
    for name, inner in wanted.items():
        if name in ("and", "or"):
            hits = [matches(kind, part, row) for part in inner]
            results.append(all(hits) if name == "and" else any(hits))
            continue
        check(name in INPUTS[kind], f"{kind} has no {name}")
        target = INPUTS[kind][name]
        value = None if row is None else row.get(_RENAMED.get(name, name))
        if target.endswith("Comparator"):
            results.append(_compare(target, inner, value))
        else:
            results.append(matches(target, inner, value) and value is not None)
    return all(results)


Cut = Callable[[str, list[Any], int, str | None, bool], tuple[list[Any], str | None]]


@dataclass
class Engine:
    """Answers a parsed query from plain rows. ``cut`` pages, ``sees`` hides rows."""

    cut: Cut
    sees: Callable[[str, dict[str, Any]], bool]

    def answer(
        self, fields: list[Field], roots: dict[str, list[Any]]
    ) -> tuple[dict[str, Any], int]:
        self.validate(fields, "Query")
        cost = math.ceil(complexity(fields))
        check(cost <= MAX_COMPLEXITY, f"the query costs {cost} points, more than Linear allows")
        return self._object(fields, "Query", roots, "") or {}, cost

    def validate(self, fields: list[Field], type_name: str) -> None:
        for entry in fields:
            check(entry.name in TYPES[type_name], f"{type_name} has no field {entry.name}")
            kind = TYPES[type_name][entry.name]
            check(bool(entry.fields) == bool(kind), f"{entry.name} has a wrong selection")
            if kind.endswith("Connection"):
                allowed = {*_LIST.split()}
                if (type_name, entry.name) in FILTERS:
                    allowed.add("filter")
                check(set(entry.args) <= allowed, f"unknown arguments {sorted(entry.args)}")
                first = entry.args.get("first") or 50
                check(1 <= first <= MAX_FIRST, "first is between 1 and 250")
                check(
                    entry.args.get("orderBy", "createdAt") in ("createdAt", "updatedAt"),
                    "an unknown order",
                )
                for part in entry.fields:
                    check(part.name in ("nodes", "pageInfo"), "an unknown part of a list")
                    node = kind.removesuffix("Connection")
                    self.validate(part.fields, node if part.name == "nodes" else "PageInfo")
            else:
                check(not entry.args, f"{entry.name} takes no arguments")
                self.validate(entry.fields, kind or "PageInfo")

    def _object(self, fields: list[Field], type_name: str, row: Any, where: str) -> Any:
        if row is None:
            return None
        found: dict[str, Any] = {}
        for entry in fields:
            kind = TYPES[type_name][entry.name]
            if kind.endswith("Connection"):
                place = f"{where}/{entry.name}"
                rows = row.get(entry.name) or []
                found[entry.name] = self._list(entry, type_name, kind, rows, place)
            elif kind:
                found[entry.name] = self._object(entry.fields, kind, row.get(entry.name), where)
            else:
                found[entry.name] = row.get(entry.name)
        return found

    def _list(
        self, entry: Field, owner: str, kind: str, rows: list[Any], where: str
    ) -> dict[str, Any]:
        node = kind.removesuffix("Connection")
        wanted = entry.args.get("filter")
        archived = entry.args.get("includeArchived") or False
        rows = [
            row for row in rows if self.sees(node, row) and (archived or not row.get("archivedAt"))
        ]
        if wanted is not None:
            rows = [row for row in rows if matches(FILTERS[owner, entry.name], wanted, row)]
        order = entry.args.get("orderBy", "createdAt")
        rows.sort(key=lambda row: (row[order], row["id"]), reverse=True)
        listing = f"{where} {json.dumps([wanted, archived, order], sort_keys=True)}"
        page, following = self.cut(
            listing, rows, entry.args.get("first") or 50, entry.args.get("after"), owner == "Query"
        )
        info = {
            "hasNextPage": following is not None,
            "endCursor": following or (page[-1]["id"] if page else None),
            "hasPreviousPage": bool(entry.args.get("after")),
            "startCursor": page[0]["id"] if page else None,
        }
        parts: dict[str, Any] = {}
        for part in entry.fields:
            parts[part.name] = (
                {inner.name: info[inner.name] for inner in part.fields}
                if part.name == "pageInfo"
                else [self._object(part.fields, node, r, f"{where}/{r['id']}") for r in page]
            )
        return parts
