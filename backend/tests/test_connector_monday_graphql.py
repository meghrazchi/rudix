"""A small GraphQL executor for the simulated monday.com, and what the queries may contain.

``TYPES`` is written by hand from the public schema of API version 2026-10. A field or argument
that is not in it fails the test, so the connector cannot ask for something undocumented.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

import pytest

from app.domains.connectors.providers.monday import queries

# ``name(arguments):Type``; a field without a type is a plain value.
_SCHEMA = {
    "Query": """
        boards(ids state limit page order_by hierarchy_types):Board items(ids limit):Item
        next_items_page(cursor limit):ItemsResponse docs(object_ids limit):Document me:User
        replies(board_ids created_at_from limit):Reply
        export_markdown_from_doc(docId):ExportMarkdownResult assets(ids):Asset teams(ids):Team
        workspaces(ids):Workspace users(status user_kind limit page):User
    """,
    "Board": """
        id name state type board_kind workspace_id url workspace:Workspace owners:User
        subscribers:User team_owners(limit page):Team team_subscribers(limit page):Team
        columns:Column groups:Group items_page(limit cursor query_params):ItemsResponse
        updates(limit page):Update activity_logs(from limit page):ActivityLogType
    """,
    "ItemsResponse": "cursor items:Item",
    "Item": """
        id name state url updated_at board:Board group:Group parent_item:Item
        column_values:ColumnValue subitems:Item updates(limit page):Update assets:Asset
    """,
    "ColumnValue": "id type text column:Column",
    "DocValue": "file:FileDocValue",
    "FileValue": "files:FileValueItem",
    "FileValueItem": "",
    "FileDocValue": "object_id",
    "Column": "id title type",
    "Group": "id title",
    "Update": "id text_body created_at updated_at item_id creator:User assets:Asset replies:Reply",
    "Reply": "id text_body created_at creator:User assets:Asset",
    "Asset": "id name file_size created_at url public_url",
    "Document": "id object_id name url updated_at",
    "ExportMarkdownResult": "success markdown error",
    "User": "id name email status is_email_confirmed account:Account",
    "Account": "id tier is_during_trial",
    "Team": "id users(limit page):User",
    "Workspace": """
        id kind name owners_subscribers(limit page):User users_subscribers(limit page):User
        team_owners_subscribers(limit page):Team teams_subscribers(limit page):Team
    """,
    "ActivityLogType": "event data",
}
TYPES = {
    name: {
        found[1]: (found[3] or "", frozenset((found[2] or "").split()))
        for found in re.finditer(r"(\w+)(?:\(([^)]*)\))?(?::(\w+))?", text)
    }
    for name, text in _SCHEMA.items()
}
_TOKEN = re.compile(r'\.\.\.|[{}()\[\]:!$@=]|"[^"]*"|-?\d+|\w+')


@dataclass(frozen=True)
class Variable:
    name: str


@dataclass
class Selection:
    # A field name, or for a spread the fragment name or the type of an inline fragment.
    name: str
    kind: str
    arguments: dict[str, Any] = field(default_factory=dict)
    include: Any = True
    inner: list[Selection] = field(default_factory=list)


class Document:
    def __init__(self, text: str) -> None:
        self._tokens = _TOKEN.findall(text)
        assert "".join(self._tokens) == re.sub(r"[\s,]", "", text), "unreadable query"
        self.operations: list[tuple[str, str]] = []
        self.variables: set[str] = set()
        self.used: set[str] = set()
        self.selections: list[Selection] = []
        self.fragments: dict[str, tuple[str, list[Selection]]] = {}
        while self._tokens:
            kind, name = self._next(), self._next()
            if kind == "fragment":
                self._next("on")
                self.fragments[name] = (self._next(), self._selections())
                continue
            self.operations.append((kind, name))
            if self._peek("("):
                self._declare()
            self.selections = self._selections()

    def _peek(self, token: str) -> bool:
        return self._tokens[0] == token

    def _next(self, expected: str = "") -> str:
        token = self._tokens.pop(0)
        assert expected in ("", token), f"{token} instead of {expected}"
        return token

    def _declare(self) -> None:
        self._next("(")
        while not self._peek(")"):
            if self._next() == "$":
                self.variables.add(self._next())
        self._next(")")

    def _value(self) -> Any:
        token = self._next()
        if token == "$":
            self.used.add(self._tokens[0])
            return Variable(self._next())
        if token == "[":
            values = []
            while not self._peek("]"):
                values.append(self._value())
            self._next("]")
            return values
        if token == "{":
            return self._pairs("}")
        return int(token) if token.lstrip("-").isdecimal() else token.strip('"')

    def _pairs(self, end: str) -> dict[str, Any]:
        pairs = {}
        while not self._peek(end):
            name = self._next()
            self._next(":")
            pairs[name] = self._value()
        self._next(end)
        return pairs

    def _selections(self) -> list[Selection]:
        self._next("{")
        found = []
        while not self._peek("}"):
            token = self._next()
            entry = Selection(token, "field")
            if token == "..." and self._peek("on"):
                self._next()
                entry = Selection(self._next(), "inline")
            elif token == "...":
                entry = Selection(self._next(), "spread")
            if self._peek("("):
                self._next()
                entry.arguments = self._pairs(")")
            if self._peek("@"):
                self._next()
                self._next("include")
                self._next("(")
                entry.include = self._pairs(")")["if"]
            if self._peek("{"):
                entry.inner = self._selections()
            found.append(entry)
        self._next("}")
        return found


def check_fields(document: Document) -> None:
    """Every field and argument is documented, also those of a part that is not included."""

    def walk(kind: str, selections: list[Selection]) -> None:
        for entry in selections:
            if entry.kind == "spread":
                on, inner = document.fragments[entry.name]
                assert on == kind, f"{entry.name} is for {on}, not {kind}"
                walk(on, inner)
            elif entry.kind == "inline":
                walk(entry.name, entry.inner)
            else:
                assert entry.name in TYPES[kind], f"{kind} has no {entry.name}"
                inner_kind, known = TYPES[kind][entry.name]
                assert set(entry.arguments) <= known, f"arguments of {kind}.{entry.name}"
                assert bool(inner_kind) == bool(entry.inner), f"parts of {kind}.{entry.name}"
                walk(inner_kind, entry.inner)

    walk("Query", document.selections)


def execute(text: str, variables: dict[str, Any], root: dict[str, Any]) -> dict[str, Any]:
    """The ``data`` of the answer. A value of ``root`` may be a function of the arguments."""
    document = Document(text)
    assert document.variables == set(variables) == document.used, "variables do not match"
    check_fields(document)

    def filled(value: Any) -> Any:
        if isinstance(value, Variable):
            return variables[value.name]
        if isinstance(value, dict):
            return {name: filled(entry) for name, entry in value.items()}
        return [filled(entry) for entry in value] if isinstance(value, list) else value

    def read(kind: str, value: Any, selections: list[Selection]) -> Any:
        if isinstance(value, list):
            return [read(kind, entry, selections) for entry in value]
        if value is None:
            return None
        answer: dict[str, Any] = {}
        for entry in selections:
            if not filled(entry.include):
                continue
            if entry.kind == "spread":
                answer |= read(kind, value, document.fragments[entry.name][1])
            elif entry.kind == "inline":
                if value.get("__typename") == entry.name:
                    answer |= read(entry.name, value, entry.inner)
            else:
                result = value.get(entry.name)
                if callable(result):
                    given = {name: filled(one) for name, one in entry.arguments.items()}
                    result = result(**given)
                inner = TYPES[kind][entry.name][0]
                answer[entry.name] = read(inner, result, entry.inner) if inner else result
        return answer

    data: dict[str, Any] = read("Query", root, document.selections)
    return data


QUERIES = {name: value for name, value in vars(queries).items() if isinstance(value, queries.Query)}


@pytest.mark.parametrize("name", sorted(QUERIES))
def test_every_request_is_one_documented_read(name: str) -> None:
    """The whole package can send only these texts, and every one of them only reads."""
    document = Document(QUERIES[name].text)
    assert [kind for kind, _ in document.operations] == ["query"]
    assert document.used == document.variables
    check_fields(document)


@pytest.mark.parametrize(
    "text",
    [
        "mutation X { delete_item(item_id: 1) { id } }",
        "{ me { id } }",
        "query X { me { id } } mutation Y { delete_item(item_id: 1) { id } }",
        "subscription X { me { id } }",
        " query X { me { id } }",
    ],
)
def test_nothing_but_a_query_can_be_sent(text: str) -> None:
    with pytest.raises(ValueError, match="only queries"):
        queries.Query(text)


@pytest.mark.parametrize(
    "text", ["query X { me { password } }", "query X { me(id: 1) { id } }", "query X { me }"]
)
def test_the_executor_refuses_what_is_not_documented(text: str) -> None:
    with pytest.raises(AssertionError):
        execute(text, {}, {"me": {"id": "1"}})


def test_the_executor_answers() -> None:
    def boards(ids: list[str]) -> list[dict[str, str]]:
        return [{"id": one, "name": "B"} for one in ids]

    text = "query X($ids: [ID!]!, $a: Boolean!) { boards(ids: $ids) { id name @include(if: $a) } }"
    assert execute(text, {"ids": ["1"], "a": False}, {"boards": boards}) == {
        "boards": [{"id": "1"}]
    }
