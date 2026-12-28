"""Settings, the API address, readers, and the text of a call."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from app.domains.connectors.providers.gong.access import Directory, Rule, call_access
from app.domains.connectors.providers.gong.config import api_base, parse_config, read_sign_in
from app.domains.connectors.providers.gong.normalizer import (
    content_hash,
    document_text,
    normalize,
    participants,
)
from app.domains.connectors.schemas.access import ItemAccess, ItemAccessMode
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorPermissionError,
)
from tests.test_connector_gong_fake import (
    CONNECTION,
    ORG,
    FakeGong,
    call,
    credential,
    party,
    said,
)

# -- settings and address ----------------------------------------------------------------------


@pytest.mark.parametrize("host", ["us-12345.api.gong.io", "company-17.api.gong.io", "api.gong.io"])
def test_hosts_of_gong(host: str) -> None:
    assert api_base(f"https://{host}") == api_base(f"https://{host}/") == f"https://{host}"


@pytest.mark.parametrize(
    "address",
    [
        None,
        "",
        "http://us-1.api.gong.io",
        "https://us-1.api.gong.io.evil.test",
        "https://evil.test/us-1.api.gong.io",
        "https://evil-api.gong.io",
        "https://a.b.api.gong.io",
        "https://us-1.api.gong.io:8443",
        "https://us-1.api.gong.io:x",
        "https://user@us-1.api.gong.io",
        "https://us-1.api.gong.io/path",
        "https://us-1.api.gong.io?x=1",
        "https://us-1.api.gong.io#x",
        "https://169.254.169.254",
        "https://[broken",
    ],
)
def test_the_token_goes_to_no_other_host(address: Any) -> None:
    with pytest.raises(ConnectorAuthError, match="valid API address"):
        api_base(address)


def test_the_token_is_needed_and_not_shown() -> None:
    assert "placeholder-token" not in repr(read_sign_in(credential()))
    with pytest.raises(ConnectorAuthError, match="not connected"):
        read_sign_in(credential(access_token=" "))


def test_settings() -> None:
    assert parse_config({"workspaces": ["7"]}).history_months == 12
    for workspaces in (None, [], ["7", "8"], "7", [7], ["x"], ["7/../8"]):
        with pytest.raises(ConnectorPermissionError, match="workspace"):
            parse_config({"workspaces": workspaces})
    for months in (0, 61, True, "3"):
        with pytest.raises(ConnectorPermissionError, match="history"):
            parse_config({"workspaces": ["7"], "history_months": months})


# -- readers -------------------------------------------------------------------------------------


def groups(entry: dict[str, Any]) -> list[str]:
    access = call_access(entry, "7")
    assert access.mode is ItemAccessMode.restricted
    return [reader.provider_id for reader in access.readers]


def test_readers_of_a_call_are_groups_of_colleagues() -> None:
    entry = call("1")
    entry["parties"] += [
        party("Invited", "12", methods=["Invitee"]),
        party("Partner", "13", affiliation="External"),
        party("Unclear", "14", affiliation="Unknown"),
        party("Strange", "x1"),
    ]
    assert groups(entry) == ["all:7", "part:7:11", "part:7:12"]


def test_a_private_call_is_for_its_owner_and_colleagues_who_were_there() -> None:
    entry = call("1", isPrivate=True)
    entry["parties"] += [party("Invited", "12", methods=["Invitee"]), party("There", "15")]
    assert groups(entry) == ["own:7:11", "own:7:15"]


def test_a_private_call_without_known_colleagues_is_for_nobody() -> None:
    entry = call("1", isPrivate=True, primaryUserId=None)
    entry["parties"] = [party("Bert")]
    assert groups(entry) == []


@pytest.mark.parametrize(
    "change",
    [
        {"isPrivate": None},
        {"isPrivate": "false"},
        {"workspaceId": None},
        {"workspaceId": "8"},
    ],
)
def test_an_incomplete_call_is_closed(change: dict[str, Any]) -> None:
    assert call_access(call("1", **change), "7") == ItemAccess.unknown()


@pytest.mark.parametrize("parties", [None, "x", ["x"]])
def test_a_call_without_participants_is_closed(parties: Any) -> None:
    assert call_access({**call("1"), "parties": parties}, "7") == ItemAccess.unknown()


# 10 leads 11 and 12; 11 leads 13. 20 leads 21.
_MANAGERS = {"11": "10", "12": "10", "13": "11", "21": "20"}


def directory(*rules: tuple[str, list[str], list[str]], **managers: str) -> Directory:
    above = {**_MANAGERS, **{key[1:]: value for key, value in managers.items()}}
    users = [
        {
            "id": user,
            "emailAddress": f"u{user}@example.test",
            "active": user != "99",
            "managerId": above.get(user),
        }
        for user in ("10", "11", "12", "13", "20", "21", "99")
    ]
    return Directory.of(
        "7",
        users,
        [
            Rule.of(
                {"callsAccess": {"permissionLevel": level, "teamLeadIds": leads}},
                [{"id": person} for person in people],
            )
            for level, leads, people in rules
        ],
    )


def people(found: Directory, group: str) -> list[str]:
    members = found.group(group)
    assert members.group_id == group
    assert all(m.email == f"u{m.provider_id}@example.test" for m in members.members)
    return [member.provider_id for member in members.members]


def test_everybody_whose_profile_opens_all_calls() -> None:
    # 99 is not active, and 98 (support staff of Gong) is not in the list of users.
    found = directory(("all", [], ["10", "99", "98"]), ("own", [], ["12"]))
    assert people(found, "all:7") == ["10"]
    assert people(found, "all:8") == []


@pytest.mark.parametrize(
    ("level", "leads", "person", "of_13", "of_12", "of_10"),
    [
        ("own", [], "10", False, False, True),
        ("report-to-them", [], "10", True, True, True),
        ("report-to-them", [], "11", True, False, False),
        ("managers-team", [], "11", False, True, True),
        ("managers-team", [], "13", True, False, False),
        ("own", ["10"], "21", True, True, False),
        ("none", ["10"], "21", False, False, False),
        ("account", [], "13", False, False, False),
        ("", [], "13", False, False, False),
    ],
)
def test_levels_of_a_profile(
    level: str, leads: list[str], person: str, of_13: bool, of_12: bool, of_10: bool
) -> None:
    found = directory((level, leads, [person]))
    seen = [person in people(found, f"part:7:{user}") for user in ("13", "12", "10")]
    assert seen == [of_13, of_12, of_10]
    # Only the person, and only with a profile that opens their own calls.
    assert set(people(found, f"own:7:{person}")) <= {person}
    assert people(found, "own:7:12") == []


def test_a_person_with_and_without_a_profile() -> None:
    found = directory(("own", [], ["12"]))
    assert people(found, "own:7:12") == people(found, "part:7:12") == ["12"]
    assert people(found, "own:7:11") == people(found, "part:7:11") == []
    assert people(found, "own:8:12") == people(found, "nonsense") == []


def test_managers_in_a_circle_end() -> None:
    found = directory(("report-to-them", [], ["10", "13"]), _10="13")
    assert people(found, "part:7:11") == ["10", "13"]


def test_a_profile_without_call_access_opens_nothing() -> None:
    assert Rule.of({}, []) == Rule("", frozenset(), frozenset())


async def test_members_are_read_once_per_run(monkeypatch: pytest.MonkeyPatch) -> None:
    async def no_wait(_: float) -> None: ...

    monkeypatch.setattr(asyncio, "sleep", no_wait)
    fake = FakeGong()
    fake.size = 1
    fake.users = [
        {"id": "11", "emailAddress": "Olga@example.test", "active": True},
        {"id": "12", "active": True},
    ]
    fake.profiles = [{"id": "1", "callsAccess": {"permissionLevel": "all"}}]
    fake.members = {"1": [{"id": "11"}, {"id": "12"}]}
    for _ in range(2):
        found = await fake.adapter.fetch_group_members(
            group_ids=["all:7", "own:7:11"], decrypted_credential=credential()
        )
        assert [[m.email for m in group.members] for group in found] == [
            ["olga@example.test", None],
            ["olga@example.test"],
        ]
    assert len(fake.requests) == 4
    assert fake.asked("/v2/calls/extensive") == []


# -- text ------------------------------------------------------------------------------------------


def test_document() -> None:
    entry = call("1", title="Discovery", started="2026-06-01T10:00:00+02:00")
    entry["parties"] = [
        party("Olga  Stone", "11", title="Account\nExecutive", speakerId="s1"),
        party("Bert", speakerId="s2"),
        party("Una", affiliation="Unknown", speakerId=None),
        party("", speakerId="s3"),
    ]
    transcript = {
        "transcript": [
            *said(("s2", 3_725_000, "Goodbye.")),
            *said(("s1", 1000, "Hello."), ("s1", 2000, "How are\nyou?"), ("s2", 3000, "Fine.")),
            *said(("s3", 4000, "Who is this?"), ("s4", 5000, "Me."), ("s3", 6000, "Ah.")),
            {"speakerId": "s1", "sentences": [{"text": " ", "start": 1}]},
            {"speakerId": "s1"},
        ]
    }
    assert document_text(entry, transcript) == (
        "Discovery\n\n"
        "Call date: 2026-06-01 08:00 UTC\n"
        "Duration: 10 min\n"
        "Participants: Bert (external); Olga Stone (call owner, internal, Account Executive); Una\n"
        "\n"
        "[00:00:01] Olga Stone: Hello. How are you?\n\n"
        "[00:00:03] Bert: Fine.\n\n"
        "[00:00:04] Speaker 1: Who is this?\n\n"
        "[00:00:05] Speaker 2: Me.\n\n"
        "[00:00:06] Speaker 1: Ah.\n\n"
        "[01:02:05] Bert: Goodbye.\n"
    )


def test_a_document_never_holds_addresses_or_numbers() -> None:
    text = document_text(call("1"), {"transcript": said(("s-Bert", 0, "Hi"))}) or ""
    assert "@" not in text and "555" not in text


def test_long_monologues_get_paragraphs_and_odd_ones_do_not_fail() -> None:
    lines = said(*(("s-Olga", n * 1000, "word " * 50) for n in range(10)))
    text = document_text(call("1"), {"transcript": lines}) or ""
    assert text.count("Olga: ") == 2
    sparse = {"metaData": {"id": "1", "started": "yesterday"}}
    odd = {"transcript": [{"sentences": [{"text": "Hi"}]}]}
    assert document_text(sparse, odd) == "Gong call\n\n[00:00:00] Speaker 1: Hi\n"
    assert document_text(sparse, {"transcript": None}) is None


def test_the_hash_follows_what_is_in_the_document() -> None:
    entry = call("1")
    before = content_hash(entry)
    turned = {**entry, "parties": entry["parties"][::-1]}
    assert content_hash(turned) == before
    for same in ({"isPrivate": True}, {"url": "https://app.gong.io/x"}, {"primaryUserId": "11"}):
        assert content_hash({**entry, "metaData": {**entry["metaData"], **same}}) == before
    for other in ({"title": "New"}, {"duration": 5}, {"language": "deu"}, {"primaryUserId": "9"}):
        assert content_hash({**entry, "metaData": {**entry["metaData"], **other}}) != before
    assert content_hash({**entry, "parties": entry["parties"][:1]}) != before


@pytest.mark.parametrize(
    ("url", "kept"),
    [
        ("https://app.gong.io/call?id=1", True),
        ("https://gong.io/call?id=1", True),
        ("https://gong.io.evil.test/call", False),
        ("https://x@app.gong.io/call", False),
        ("javascript:alert(1)", False),
        ("https://[broken", False),
        (None, False),
        ("https://app.gong.io/" + "x" * 2048, False),
    ],
)
def test_the_link_goes_to_gong(url: str | None, kept: bool) -> None:
    item = normalize(
        call("1", url=url, duration=None),
        workspace="7",
        organization_id=ORG,  # type: ignore[arg-type]
        connection_id=CONNECTION,  # type: ignore[arg-type]
    )
    assert item.source_url == (url if kept else "https://app.gong.io/call?id=1")
    assert item.metadata == {}


def test_participants_of_a_strange_call() -> None:
    assert participants({**call("1"), "parties": None}) == []
    many = {**call("1"), "parties": [party(f"P{n}") for n in range(300)]}
    assert len(participants(many)) == 100
    naive = call("1", started="2026-06-01T10:00:00")
    assert "10:00 UTC" in (document_text(naive, {"transcript": said(("s", 0, "Hi"))}) or "")
