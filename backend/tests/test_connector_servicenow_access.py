"""ServiceNow access: user criteria, article rules, ticket readers, group members."""

from __future__ import annotations

import httpx
import pytest

from app.domains.connectors.providers.servicenow import walker
from app.domains.connectors.providers.servicenow.access import ReadRule
from app.domains.connectors.providers.servicenow.client import ServiceNowClient
from app.domains.connectors.providers.servicenow.directory import Directory, NotProvableError
from app.domains.connectors.providers.servicenow.settings import parse_settings
from app.domains.connectors.schemas.access import ItemAccess, ItemAccessMode
from tests.test_connector_servicenow_fake import (
    FakeServiceNow,
    adapter_for,
    credential,
    full,
    sid,
)

UNKNOWN = ItemAccess.unknown()
BASE_GROUP = f"kb:{sid(1)}"
ARTICLE_GROUP = f"article:{sid(101)}"


@pytest.fixture
def fake() -> FakeServiceNow:
    """Users 10 to 13 are in group 40; 13 is inactive. Criterion 50 lets the group in."""
    server = FakeServiceNow()
    for number in (10, 11, 12):
        server.user(number, company=sid(70))
    server.user(13, active="false")
    for number in (10, 11, 12, 13):
        server.member(number + 400, number, group=40)
    server.member(500, 10, role="itil")
    server.criterion(50, group=sid(40))
    server.base(1, can=(50,))
    server.article(101)
    return server


async def article(fake: FakeServiceNow, **config: object) -> ItemAccess:
    items, _ = await full(fake, tables=["kb_knowledge"], **config)
    access: ItemAccess = items[f"kb_knowledge:{sid(101)}"].access
    return access


async def ticket(fake: FakeServiceNow, table: str = "incident", **config: object) -> ItemAccess:
    items, _ = await full(fake, tables=[table], **config)
    access: ItemAccess = next(iter(items.values())).access
    return access


async def members(
    fake: FakeServiceNow, *groups: str, **config: object
) -> dict[str, list[tuple[str, str | None]]]:
    found = await adapter_for(fake).fetch_group_members(
        group_ids=groups, decrypted_credential=credential(**config)
    )
    return {g.group_id: [(m.provider_id, m.email) for m in g.members] for g in found}


def only(*numbers: int) -> list[tuple[str, None]]:
    return [(sid(number), None) for number in numbers]


async def test_article_uses_the_group_of_its_base(fake: FakeServiceNow) -> None:
    access = await article(fake)
    assert access.mode is ItemAccessMode.restricted
    assert [reader.provider_id for reader in access.readers] == [BASE_GROUP]
    assert await members(fake, BASE_GROUP) == {BASE_GROUP: only(10, 11, 12)}
    del fake.tables["sys_user_grmember"][0]
    assert await members(fake, BASE_GROUP) == {BASE_GROUP: only(11, 12)}


async def test_emails_only_when_the_admin_trusts_them(fake: FakeServiceNow) -> None:
    found = await members(fake, BASE_GROUP, trust_user_emails=True)
    assert found[BASE_GROUP][0] == (sid(10), "user10@example.com")


async def test_cannot_read_wins(fake: FakeServiceNow) -> None:
    fake.criterion(51, user=sid(11), active="false")
    fake.link("cannot", 60, 1, 51)
    assert (await article(fake)).mode is ItemAccessMode.restricted
    assert await members(fake, BASE_GROUP) == {BASE_GROUP: only(10, 12)}


async def test_match_all_needs_every_list(fake: FakeServiceNow) -> None:
    fake.criterion(52, group=sid(40), user=f"{sid(10)},{sid(11)}", match_all="true")
    fake.tables["kb_uc_can_read_mtom"][0]["user_criteria"] = sid(52)
    fake.criterion(53, group=sid(40), user=sid(10), match_all="true")
    fake.link("cannot", 60, 1, 53)
    assert await members(fake, BASE_GROUP) == {BASE_GROUP: only(11)}


@pytest.mark.parametrize(
    "change",
    [
        {"advanced": "true"},
        {"group": ""},
        {"group": "a^ORactive=true"},
    ],
)
async def test_criteria_that_cannot_be_evaluated_are_unknown(
    fake: FakeServiceNow, change: dict[str, str]
) -> None:
    fake.tables["user_criteria"][0].update(change)
    assert await article(fake) == UNKNOWN
    assert await members(fake, BASE_GROUP) == {BASE_GROUP: []}


async def test_one_usable_can_read_criterion_is_enough(fake: FakeServiceNow) -> None:
    fake.criterion(54, advanced="true")
    fake.link("can", 61, 1, 54)
    fake.criterion(55, user=sid(13), active="false")
    fake.link("can", 62, 1, 55)
    assert (await article(fake)).mode is ItemAccessMode.restricted
    assert await members(fake, BASE_GROUP) == {BASE_GROUP: only(10, 11, 12)}


@pytest.mark.parametrize("change", [{"advanced": "true"}, {"company": sid(70)}])
async def test_unclear_cannot_read_closes_the_base(
    fake: FakeServiceNow, change: dict[str, str]
) -> None:
    fake.criterion(56, **{"user": sid(11), **change})
    fake.link("cannot", 60, 1, 56)
    assert await article(fake) == UNKNOWN
    assert await members(fake, BASE_GROUP) == {BASE_GROUP: []}


async def test_hidden_or_missing_rules_are_unknown(fake: FakeServiceNow) -> None:
    link = fake.link("cannot", 60, 1, 50)
    fake.hidden = {link["sys_id"]}
    assert await article(fake) == UNKNOWN
    fake.hidden = set()
    link["kb_knowledge_base"] = ""
    assert await article(fake) == UNKNOWN
    fake.tables["kb_uc_cannot_read_mtom"].clear()
    fake.hidden_fields = {"match_all"}
    assert await article(fake) == UNKNOWN
    fake.hidden_fields = {"cannot_read_user_criteria"}
    assert await article(fake) == UNKNOWN
    fake.hidden_fields = set()
    fake.tables["kb_uc_can_read_mtom"].clear()
    assert await article(fake) == UNKNOWN


async def test_base_that_is_hidden_old_or_of_one_domain(fake: FakeServiceNow) -> None:
    base = fake.tables["kb_knowledge_base"][0]
    base["kb_version"] = "2"
    assert await article(fake) == UNKNOWN
    base.update(kb_version="3", sys_domain=sid(80))
    assert await article(fake) == UNKNOWN
    base["sys_domain"] = "global"
    assert (await article(fake)).mode is ItemAccessMode.restricted
    fake.hidden = {sid(1)}
    assert await article(fake) == UNKNOWN
    assert await members(fake, BASE_GROUP) == {BASE_GROUP: []}


async def test_refused_rules(fake: FakeServiceNow) -> None:
    fake.status["user_criteria"] = 403
    assert await article(fake) == UNKNOWN
    # Left out: the stored members stay until ServiceNow answers again.
    assert await members(fake, BASE_GROUP, ARTICLE_GROUP, "role:itil") == {"role:itil": []}


async def test_article_with_rules_of_its_own(fake: FakeServiceNow) -> None:
    row = fake.tables["kb_knowledge"][0]
    fake.criterion(57, company=sid(70))
    fake.criterion(58, user=sid(12))
    row.update(can_read_user_criteria=sid(57), cannot_read_user_criteria=sid(58))
    access = await article(fake)
    assert [reader.provider_id for reader in access.readers] == [ARTICLE_GROUP]
    groups = (ARTICLE_GROUP, BASE_GROUP)
    assert await members(fake, *groups) == {
        ARTICLE_GROUP: only(10, 11),
        BASE_GROUP: only(10, 11, 12),
    }
    row["roles"] = "itil"
    assert await members(fake, ARTICLE_GROUP) == {ARTICLE_GROUP: only(10)}
    row.update(can_read_user_criteria="", cannot_read_user_criteria="", roles="public,itil")
    assert [reader.provider_id for reader in (await article(fake)).readers] == [BASE_GROUP]


async def test_article_group_closes(fake: FakeServiceNow) -> None:
    row = fake.tables["kb_knowledge"][0]
    row["can_read_user_criteria"] = "not an id"
    assert await article(fake) == UNKNOWN
    assert await members(fake, ARTICLE_GROUP) == {ARTICLE_GROUP: []}
    row.update(can_read_user_criteria="", roles="itil", workflow_state="retired")
    assert await members(fake, ARTICLE_GROUP) == {ARTICLE_GROUP: []}
    row["workflow_state"] = "published"
    fake.tables["kb_knowledge_base"][0]["active"] = "false"
    assert await members(fake, ARTICLE_GROUP) == {ARTICLE_GROUP: []}
    fake.tables["kb_knowledge_base"][0]["active"] = "true"
    assert await members(fake, ARTICLE_GROUP) == {ARTICLE_GROUP: only(10)}
    row["roles"] = "not a role"
    assert await article(fake) == UNKNOWN
    assert await members(fake, ARTICLE_GROUP) == {ARTICLE_GROUP: []}
    fake.tables["kb_knowledge"].clear()
    assert await members(fake, ARTICLE_GROUP, "other:1") == {ARTICLE_GROUP: [], "other:1": []}


async def test_refused_article_criteria(fake: FakeServiceNow) -> None:
    fake.tables["kb_knowledge"][0]["can_read_user_criteria"] = sid(59)

    def refuse(table: str, params: dict[str, str]) -> httpx.Response | None:
        if table == "user_criteria" and sid(59) in params["sysparm_query"]:
            return httpx.Response(403)
        return None

    fake.before = refuse
    assert await article(fake) == UNKNOWN


async def test_hidden_members(fake: FakeServiceNow) -> None:
    """A hidden member is missing from "can read", and closes a "cannot read"."""
    fake.hidden = {sid(410)}
    assert await members(fake, BASE_GROUP) == {BASE_GROUP: only(11, 12)}
    fake.member(420, 12, group=41)
    fake.criterion(51, group=sid(41))
    fake.link("cannot", 60, 1, 51)
    fake.hidden = {sid(420)}
    assert await members(fake, BASE_GROUP) == {BASE_GROUP: []}
    fake.hidden = set()
    fake.tables["sys_user_grmember"][-1]["user"] = ""
    assert await members(fake, BASE_GROUP) == {BASE_GROUP: []}


async def test_rule_with_a_missing_cannot_read_criterion_lets_nobody_in() -> None:
    client = ServiceNowClient(parse_settings(credential()))
    with pytest.raises(NotProvableError):
        await Directory(client).apply(ReadRule(cannot=(sid(1),)), {}, None)


async def test_large_groups_are_read_in_pages(
    fake: FakeServiceNow, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(walker, "READ_LIMIT", 2)
    assert await members(fake, BASE_GROUP) == {BASE_GROUP: only(10, 11, 12)}
    fake.hidden = {sid(410), sid(411)}
    assert await members(fake, BASE_GROUP) == {BASE_GROUP: []}
    fake.hidden = set()
    monkeypatch.setattr(walker, "MAX_READ_ROWS", 2)
    assert await members(fake, BASE_GROUP) == {BASE_GROUP: only(10, 11)}


async def test_incident_readers(fake: FakeServiceNow) -> None:
    fake.ticket(201, caller_id=sid(10), opened_by=sid(13))
    access = await ticket(fake)
    assert [(r.kind, r.provider_id) for r in access.readers] == [("user", sid(10))]
    access = await ticket(fake, ticket_reader_roles=["itil", "sn_change_read"])
    assert [(r.kind, r.provider_id) for r in access.readers] == [
        ("group", "role:itil"),
        ("user", sid(10)),
    ]
    fake.tables["incident"][0]["sys_domain"] = sid(80)
    assert await ticket(fake, ticket_reader_roles=["itil"]) == UNKNOWN


async def test_ticket_without_known_readers_is_unknown(fake: FakeServiceNow) -> None:
    fake.ticket(201, caller_id=sid(13))
    assert await ticket(fake) == UNKNOWN
    fake.tables["incident"][0]["caller_id"] = sid(10)
    fake.status["sys_user"] = 403
    assert await ticket(fake) == UNKNOWN
    fake.ticket(301, "problem", opened_by=sid(10))
    assert await ticket(fake, "problem") == UNKNOWN


async def test_role_members(fake: FakeServiceNow) -> None:
    config = {"ticket_reader_roles": ["itil"]}
    assert await members(fake, "role:itil", **config) == {"role:itil": only(10)}
    assert await members(fake, "role:itil") == {"role:itil": []}
    fake.tables["sys_user_has_role"][0]["state"] = "requested"
    assert await members(fake, "role:itil", **config) == {"role:itil": []}
    fake.status["sys_user_has_role"] = 403
    assert await members(fake, "role:itil", **config) == {}
