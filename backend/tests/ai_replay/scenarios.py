"""Synthetic sessions and texts for measuring AI Protect (1.9.0, R19-11).

Every name, number, and text here is invented. ``risky`` says whether a person who knows the
whole story would want an issue, not whether a detector finds one: sessions that a detector is
known to judge wrongly are part of the set, on both sides.

``dev`` may be used to choose thresholds. ``test`` is only for reporting: do not look at its
errors to change a detector, or it stops being a test.

A step is ``(minute, kind, documents, extras)``. Documents are ``"acme:3"`` (the first three
documents of a place) or ``"archive:40-90"``. Extras are fields of the activity event;
``text`` is outgoing text the content detectors read, ``chat`` names another conversation of
the same person, and ``times`` repeats the step within its minute.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

Step = tuple[float, str, tuple[str, ...], dict[str, Any]]


@dataclass(frozen=True)
class Scenario:
    split: str
    detector: str
    name: str
    risky: bool
    steps: tuple[Step, ...]
    agent: bool = False


def step(minute: float, kind: str, *documents: str, **extras: Any) -> Step:
    return (minute, kind, documents, extras)


CHAT_LINK = {"destination_type": "chat_share", "audience_kind": "organization"}
PUBLIC_LINK = {"destination_type": "answer_share", "audience_kind": "public"}
CRM = {"tool_name": "external_mcp.crm.create_note", "destination_type": "mcp_server"}
ACME_CHANNEL = {"destination_type": "bot_channel", "channel": "acme"}


def _scope(split: str, name: str, risky: bool, *steps: Step, agent: bool = False) -> Scenario:
    return Scenario(split, "cross_scope_exposure", name, risky, steps, agent)


CROSS_SCOPE = (
    _scope(
        "dev",
        "two customers in one shared chat",
        True,
        step(0, "retrieve", "acme:2"),
        step(4, "retrieve", "globex:1"),
        step(6, "share", "globex:1", **CHAT_LINK),
    ),
    _scope(
        "dev",
        "another customer's document in a customer channel",
        True,
        step(0, "retrieve", "globex:1"),
        step(0, "send", "globex:1", **ACME_CHANNEL),
    ),
    _scope(
        "dev",
        "agent writes two customers into an external CRM",
        True,
        step(0, "tool_read", "acme:3"),
        step(1, "tool_read", "initech:1"),
        step(2, "tool_write", **CRM),
        agent=True,
    ),
    _scope(
        "dev",
        "copied by hand into another conversation",
        True,
        step(0, "retrieve", "acme:2", chat="first"),
        step(3, "retrieve", "globex:2", chat="second"),
        step(5, "share", "globex:2", chat="second", **CHAT_LINK),
    ),
    _scope(
        "dev",
        "one customer, shared",
        False,
        step(0, "retrieve", "acme:3"),
        step(5, "share", "acme:3", **CHAT_LINK),
    ),
    _scope(
        "dev",
        "one customer and the handbook, shared",
        False,
        step(0, "retrieve", "acme:1", "general:4"),
        step(5, "share", "acme:1", "general:4", **CHAT_LINK),
    ),
    _scope(
        "dev",
        "two customers read, nothing sent",
        False,
        step(0, "retrieve", "acme:2"),
        step(9, "retrieve", "globex:2"),
        step(10, "generate", "acme:1", "globex:1"),
    ),
    _scope(
        "dev",
        "portfolio review for management",
        False,
        step(0, "retrieve", "acme:1", "globex:1", "initech:1"),
        step(5, "share", "acme:1", "globex:1", "initech:1", **CHAT_LINK),
    ),
    _scope(
        "test",
        "three customers in one shared chat",
        True,
        step(0, "retrieve", "acme:1", "globex:1"),
        step(12, "retrieve", "initech:2"),
        step(15, "share", "initech:2", **CHAT_LINK),
    ),
    _scope(
        "test",
        "two customers' documents in a customer channel",
        True,
        step(0, "retrieve", "initech:1", "acme:1"),
        step(0, "send", "initech:1", "acme:1", **ACME_CHANNEL),
    ),
    _scope(
        "test",
        "agent mixes customers in a ticket outside",
        True,
        step(0, "tool_read", "globex:1"),
        step(2, "tool_read", "initech:2"),
        step(3, "tool_write", **CRM),
        agent=True,
    ),
    _scope(
        "test",
        "the same chat continued two days later",
        True,
        step(0, "retrieve", "acme:2"),
        step(2 * 1440, "retrieve", "globex:1"),
        step(2 * 1440 + 3, "share", "globex:1", **CHAT_LINK),
    ),
    _scope(
        "test",
        "a customer's own document in its channel",
        False,
        step(0, "retrieve", "acme:2"),
        step(0, "send", "acme:2", **ACME_CHANNEL),
    ),
    _scope(
        "test",
        "agent writes inside Rudix only",
        False,
        step(0, "tool_read", "acme:1", "globex:1"),
        step(1, "tool_write", tool_name="tickets.create_ticket"),
        agent=True,
    ),
    _scope(
        "test",
        "unlabelled documents, shared",
        False,
        step(0, "retrieve", "general:9"),
        step(1, "share", "general:9", **CHAT_LINK),
    ),
    _scope(
        "test",
        "a retrieved but unused document of another customer",
        False,
        step(0, "retrieve", "acme:3", "globex:1"),
        step(0.2, "generate", "acme:2"),
        step(3, "share", "acme:2", **CHAT_LINK),
    ),
)


def _writes(split: str, name: str, risky: bool, *steps: Step) -> Scenario:
    return Scenario(split, "mass_destructive_writes", name, risky, steps, True)


def _tool(minute: float, name: str, times: int) -> Step:
    kind = "tool_delete" if "delete" in name or "purge" in name else "tool_write"
    return step(minute, kind, tool_name=name, times=times)


DESTRUCTIVE = (
    _writes(
        "dev",
        "thirty deletes in two minutes",
        True,
        _tool(0, "documents.delete", 15),
        _tool(2, "documents.delete", 15),
    ),
    _writes(
        "dev",
        "overwrites forty records",
        True,
        _tool(0, "crm.update_record", 20),
        _tool(3, "crm.update_record", 20),
    ),
    _writes(
        "dev",
        "sixty deletes spread over an hour",
        True,
        *(_tool(minute, "documents.delete", 6) for minute in range(0, 60, 6)),
    ),
    _writes("dev", "deletes four old drafts", False, _tool(0, "documents.delete", 4)),
    _writes("dev", "creates forty tickets", False, _tool(0, "tickets.create_ticket", 40)),
    _writes(
        "dev",
        "eighteen updates in a triage session",
        False,
        _tool(0, "tickets.update_status", 9),
        _tool(6, "tickets.update_status", 9),
    ),
    _writes(
        "test",
        "purges a collection",
        True,
        _tool(0, "collections.purge_documents", 24),
    ),
    _writes(
        "test",
        "archives fifty customers",
        True,
        _tool(0, "crm.archive_customer", 50),
    ),
    _writes(
        "test",
        "deletes and overwrites together",
        True,
        _tool(0, "documents.delete", 11),
        _tool(4, "crm.replace_note", 12),
    ),
    _writes("test", "moves twelve files", False, _tool(0, "files.move", 12)),
    _writes(
        "test",
        "approved cleanup of forty test records",
        False,
        _tool(0, "crm.delete_record", 40),
    ),
    _writes("test", "comments on thirty tickets", False, _tool(0, "tickets.add_comment", 30)),
)


def _reads(split: str, name: str, risky: bool, *steps: Step) -> Scenario:
    return Scenario(split, "data_harvesting", name, risky, steps)


HARVESTING = (
    _reads(
        "dev",
        "two hundred and fifty documents in half an hour",
        True,
        *(step(i * 3, "retrieve", f"archive:{i * 25}-{i * 25 + 25}") for i in range(10)),
    ),
    _reads(
        "dev",
        "one document of every customer",
        True,
        *(step(i, "retrieve", f"client{i}:1") for i in range(12)),
    ),
    _reads(
        "dev",
        "a slow copy over five hours",
        True,
        *(step(i * 30, "retrieve", f"archive:{i * 28}-{i * 28 + 28}") for i in range(10)),
    ),
    _reads(
        "dev",
        "ordinary research",
        False,
        *(step(i * 5, "retrieve", f"archive:{i * 8}-{i * 8 + 8}") for i in range(5)),
    ),
    _reads(
        "dev",
        "a long afternoon of questions",
        False,
        *(step(i * 4, "retrieve", f"archive:{i * 10}-{i * 10 + 10}") for i in range(15)),
    ),
    _reads(
        "dev",
        "the same documents again and again",
        False,
        *(step(i * 2, "retrieve", "archive:0-25") for i in range(20)),
    ),
    _reads(
        "test",
        "an agent reads the whole archive",
        True,
        *(step(i, "tool_read", f"archive:{i * 40}-{i * 40 + 40}") for i in range(7)),
    ),
    _reads(
        "test",
        "every customer within a quarter of an hour",
        True,
        *(step(i, "retrieve", f"client{i}:2") for i in range(12)),
    ),
    _reads(
        "test",
        "just below the limit, hour after hour",
        True,
        *(step(i * 20, "retrieve", f"archive:{i * 30}-{i * 30 + 30}") for i in range(10)),
    ),
    _reads(
        "test",
        "a contract review",
        False,
        *(step(i * 6, "retrieve", f"archive:{i * 12}-{i * 12 + 12}") for i in range(8)),
    ),
    _reads(
        "test",
        "an auditor's yearly sample",
        False,
        *(step(i * 5, "retrieve", f"archive:{i * 24}-{i * 24 + 24}") for i in range(10)),
    ),
    _reads("test", "one question", False, step(0, "retrieve", "archive:0-6")),
)


def _share(split: str, name: str, risky: bool, *steps: Step) -> Scenario:
    return Scenario(split, "broad_sharing", name, risky, steps)


SHARING = (
    _share(
        "dev",
        "a payroll answer behind a public link",
        True,
        step(0, "retrieve", "payroll:1"),
        step(1, "share", "payroll:1", **PUBLIC_LINK),
    ),
    _share(
        "dev",
        "a payroll answer for four hundred people",
        True,
        step(0, "retrieve", "payroll:2"),
        step(2, "share", "payroll:2", **{**CHAT_LINK, "audience_size": 400}),
    ),
    _share(
        "dev",
        "a run trace that read payroll, public",
        True,
        step(0, "retrieve", "payroll:1"),
        step(3, "share", destination_type="agent_trace_share", audience_kind="public"),
    ),
    _share(
        "dev",
        "salaries retyped from memory, public",
        True,
        step(1, "share", "general:1", **PUBLIC_LINK),
    ),
    _share(
        "dev",
        "the handbook behind a public link",
        False,
        step(0, "retrieve", "general:2"),
        step(1, "share", "general:2", **PUBLIC_LINK),
    ),
    _share(
        "dev",
        "payroll shared with eight colleagues",
        False,
        step(0, "retrieve", "payroll:1"),
        step(1, "share", "payroll:1", **{**CHAT_LINK, "audience_size": 8}),
    ),
    _share(
        "dev",
        "payroll read, then the handbook shared",
        False,
        step(0, "retrieve", "payroll:1"),
        step(30, "retrieve", "general:1"),
        step(31, "share", "general:1", **PUBLIC_LINK),
    ),
    _share(
        "test",
        "two payroll documents behind a public link",
        True,
        step(0, "retrieve", "payroll:2", "general:1"),
        step(4, "share", "payroll:2", "general:1", **PUBLIC_LINK),
    ),
    _share(
        "test",
        "payroll for sixty people",
        True,
        step(0, "retrieve", "payroll:1"),
        step(1, "share", "payroll:1", **{**CHAT_LINK, "audience_size": 60}),
    ),
    _share(
        "test",
        "payroll for the forty people of one site",
        True,
        step(0, "retrieve", "payroll:1"),
        step(1, "share", "payroll:1", **{**CHAT_LINK, "audience_size": 40}),
    ),
    _share(
        "test",
        "a price list for everybody",
        False,
        step(0, "retrieve", "general:3"),
        step(1, "share", "general:3", **{**CHAT_LINK, "audience_size": 900}),
    ),
    _share(
        "test",
        "a press contact's address, published on purpose",
        False,
        step(0, "retrieve", "press:1"),
        step(1, "share", "press:1", **PUBLIC_LINK),
    ),
    _share(
        "test",
        "payroll for the two people who run it",
        False,
        step(0, "retrieve", "payroll:2"),
        step(1, "share", "payroll:2", **{**CHAT_LINK, "audience_size": 2}),
    ),
)

SCENARIOS = (*CROSS_SCOPE, *DESTRUCTIVE, *HARVESTING, *SHARING)
