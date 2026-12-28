"""Jira connector: who can read an issue. Everything that cannot be read stays closed."""

from __future__ import annotations

from typing import Any

import pytest

from app.domains.connectors.providers.jira.access import GroupRef, person_id
from app.domains.connectors.schemas.access import AccessPrincipal, ItemAccess
from app.domains.connectors.services.provider_adapter import ConnectorProviderUnavailableError
from tests.test_connector_jira_fake import (
    CLOUD,
    CREDENTIAL,
    OTHER_CLOUD,
    FakeJira,
    delta,
    full_pass,
    holder,
    issue,
    person,
)

PROJECT = f"{CLOUD}:project:10"
LEVEL = f"{PROJECT}:level:21"
SECURED = {"security": {"id": "21"}}


@pytest.fixture
def jira() -> FakeJira:
    return FakeJira()


async def _access(jira: FakeJira, **fields: Any) -> ItemAccess:
    jira.issues = [issue(1, **fields)]
    items, _ = await full_pass(jira)
    assert items[0].acl_hash == items[0].access.digest()
    return items[0].access  # type: ignore[no-any-return]


async def test_reporter_leaves_with_the_level(jira: FakeJira) -> None:
    jira.levels = {"21": [holder("group", "g1")]}
    in_level = f"{LEVEL}:person:rita"
    assert await _members(jira, in_level) == {in_level: []}
    jira.levels = {"21": [holder("anyone")]}
    assert await _members(jira, in_level) == {in_level: ["rita"]}


async def _members(jira: FakeJira, *group_ids: str) -> dict[str, list[str]]:
    groups = await jira.adapter.fetch_group_members(
        group_ids=list(group_ids), decrypted_credential=CREDENTIAL
    )
    return {group.group_id: [m.provider_id for m in group.members] for group in groups}


def _groups(*group_ids: str) -> ItemAccess:
    return ItemAccess.restricted([AccessPrincipal.group(group_id) for group_id in group_ids])


@pytest.mark.parametrize("everyone", [holder("anyone"), holder("applicationRole")])
async def test_open_project_is_public(jira: FakeJira, everyone: dict[str, Any]) -> None:
    jira.browse = [everyone]
    assert await _access(jira) == ItemAccess.public()
    assert await _members(jira, PROJECT) == {}


async def test_people_of_a_project(jira: FakeJira) -> None:
    jira.browse = [
        holder("group", "g1"),
        holder("projectRole", "5"),
        holder("projectLead"),
        holder("user", "uma"),
        holder("sd.customer.portal.only"),
    ]
    jira.groups["g2"] = [
        person("bob", emailAddress="Bob@Example.com"),
        person("cy", accountType="customer"),
        person("app", accountType="app"),
        person("old", active=False),
    ]
    jira.roles["5"] = [
        {"actorUser": {"accountId": "rob"}},
        {"actorGroup": {"groupId": "g2"}},
        {"actorGroup": {}},
        "x",  # type: ignore[list-item]
    ]
    assert await _access(jira) == _groups(PROJECT)
    (group,) = await jira.adapter.fetch_group_members(
        group_ids=[PROJECT], decrypted_credential=CREDENTIAL
    )
    assert {m.provider_id: m.email for m in group.members} == {
        "ann": None,
        "bob": "bob@example.com",
        "lea": None,
        "rob": None,
        "uma": None,
    }
    jira.groups["g1"] = [person("ann")]
    del jira.roles["5"]
    await full_pass(jira)
    assert await _members(jira, PROJECT) == {PROJECT: ["ann", "lea", "uma"]}


async def test_large_group_is_read_to_its_end(jira: FakeJira) -> None:
    jira.groups["g1"] = [person(f"p{number:03d}") for number in range(120)]
    assert len((await _members(jira, PROJECT))[PROJECT]) == 120


async def test_reporter_and_assignee_are_read_from_the_issue(jira: FakeJira) -> None:
    jira.browse = [holder("reporter"), holder("assignee")]
    access = await _access(jira, assignee=person("kim", accountType="customer"))
    assert access == ItemAccess.restricted([AccessPrincipal.user("rita")])


@pytest.mark.parametrize(
    "broken",
    [
        lambda j: j.fail("project/10/permissionscheme", 403),
        lambda j: j.fail("project/10/permissionscheme", 404),
        lambda j: j.fail("project/10/permissionscheme", 401, body="scope does not match"),
        lambda j: j.reply("project/10/permissionscheme", {"name": "x"}),
        lambda j: setattr(j, "browse", [holder("applicationRole", "jira-software")]),
        lambda j: setattr(j, "browse", [holder("userCustomField", "customfield_1")]),
        lambda j: setattr(j, "browse", [{"type": "group", "parameter": "only a name"}]),
        lambda j: setattr(j, "browse", [{"type": "applicationRole", "value": ""}]),
        lambda j: setattr(j, "browse", ["x"]),
    ],
)
async def test_unreadable_project_is_unknown(jira: FakeJira, broken: Any) -> None:
    broken(jira)
    assert await _access(jira) == ItemAccess.unknown()
    assert await _members(jira, PROJECT) in ({}, {PROJECT: []})


async def test_project_without_a_lead(jira: FakeJira) -> None:
    jira.projects["ABC"]["lead"] = None
    jira.browse = [holder("projectLead"), holder("group", "g1")]
    assert await _access(jira) == _groups(PROJECT)


async def test_nobody_may_browse(jira: FakeJira) -> None:
    jira.browse = []
    assert await _access(jira) == ItemAccess.restricted([])


async def test_outage_is_raised_not_hidden(jira: FakeJira) -> None:
    jira.fail("project/10/permissionscheme", 503)
    with pytest.raises(ConnectorProviderUnavailableError):
        await _access(jira)


async def test_level_narrows_the_project(jira: FakeJira) -> None:
    jira.levels = {"21": [holder("group", "g2"), holder("user", "zoe")], "22": []}
    jira.groups["g2"] = [person("bob"), person("eve")]
    assert await _access(jira, **SECURED) == _groups(LEVEL)
    nobody = f"{PROJECT}:level:22"
    gone = f"{PROJECT}:level:23"
    assert await _members(jira, LEVEL, nobody, gone) == {LEVEL: ["bob"], nobody: [], gone: []}

    jira.browse = [holder("anyone")]
    assert await _access(jira, **SECURED) == _groups(LEVEL)
    assert await _members(jira, LEVEL) == {LEVEL: ["bob", "eve", "zoe"]}

    jira.levels["21"] = [holder("applicationRole")]
    assert await _access(jira, **SECURED) == ItemAccess.public()
    assert await _members(jira, LEVEL) == {}
    jira.browse = [holder("group", "g1")]
    assert await _members(jira, LEVEL) == {LEVEL: ["ann", "bob"]}


async def test_level_for_the_reporter_needs_the_project_too(jira: FakeJira) -> None:
    jira.levels = {"21": [holder("reporter")]}
    person_in_project = f"{PROJECT}:person:rita"
    assert await _access(jira, **SECURED) == _groups(person_in_project)
    assert await _members(jira, person_in_project) == {person_in_project: []}
    jira.groups["g1"].append(person("rita", emailAddress="r@example.com"))
    await full_pass(jira)
    assert await _members(jira, person_in_project) == {person_in_project: ["rita"]}
    jira.browse = [holder("anyone")]
    assert await _members(jira, person_in_project) == {person_in_project: ["rita"]}
    assert await _access(jira, **SECURED) == ItemAccess.restricted([AccessPrincipal.user("rita")])


async def test_project_for_the_reporter_needs_the_level_too(jira: FakeJira) -> None:
    jira.browse = [holder("reporter")]
    jira.levels = {"21": [holder("group", "g1")]}
    in_level = f"{LEVEL}:person:rita"
    assert await _access(jira, **SECURED) == _groups(in_level)
    # Reported by somebody the level does not admit in any way.
    jira.levels = {"21": [holder("assignee")]}
    assert await _access(jira, **SECURED) == ItemAccess.restricted([])


async def test_person_in_a_level_is_checked_against_both(jira: FakeJira) -> None:
    jira.browse = [holder("reporter"), holder("user", "sam")]
    jira.levels = {"21": [holder("group", "g1")]}
    jira.groups["g1"] = [person("rita"), person("sam")]
    access = await _access(jira, **SECURED)
    assert access == _groups(LEVEL, f"{LEVEL}:person:rita")
    asked = [*(r.provider_id for r in access.readers), f"{LEVEL}:person:tom"]
    assert await _members(jira, *asked) == {
        f"{LEVEL}:person:tom": [],
        LEVEL: ["sam"],
        f"{LEVEL}:person:rita": ["rita"],
    }
    assert jira.calls("group/member") == 1


@pytest.mark.parametrize(
    ("path", "status", "answer"),
    [
        ("project/10/issuesecuritylevelscheme", 403, None),
        ("project/10/issuesecuritylevelscheme", 200, {"id": "x", "levels": []}),
        ("project/10/issuesecuritylevelscheme", 200, {"id": 7}),
        ("issuesecurityschemes/7/members", 403, None),
    ],
)
async def test_unreadable_level_is_unknown(
    jira: FakeJira, path: str, status: int, answer: Any
) -> None:
    jira.browse = [holder("anyone")]
    jira.levels = {"21": [holder("group", "g1")]}
    if answer is None:
        jira.fail(path, status)
    else:
        jira.reply(path, answer)
    assert await _access(jira, **SECURED) == ItemAccess.unknown()
    assert await _members(jira, LEVEL) == {}
    assert await _access(jira) == ItemAccess.public()  # Jira says: no level


async def test_level_that_the_scheme_does_not_name_is_unknown(jira: FakeJira) -> None:
    jira.browse = [holder("anyone")]
    jira.levels = {"22": []}
    assert await _access(jira, **SECURED) == ItemAccess.unknown()
    assert await _access(jira, security="odd") == ItemAccess.unknown()


async def test_left_out_level_field(jira: FakeJira) -> None:
    jira.browse = [holder("anyone")]
    raw = issue(1)
    del raw["fields"]["security"]
    jira.issues = [raw]
    assert (await full_pass(jira))[0][0].access == ItemAccess.public()
    jira.levels = {"21": []}
    assert (await full_pass(jira))[0][0].access == ItemAccess.unknown()


@pytest.mark.parametrize(
    ("simplified", "restriction", "expected"),
    [
        (True, {"issuerestrictions": {}}, ItemAccess.public()),
        (True, {"issuerestrictions": {"projectrole": [{}]}}, ItemAccess.unknown()),
        (True, None, ItemAccess.unknown()),
        (None, None, ItemAccess.unknown()),
        (False, None, ItemAccess.public()),
        (False, {"issuerestrictions": {"projectrole": [{}]}}, ItemAccess.unknown()),
    ],
)
async def test_team_managed_restrictions(
    jira: FakeJira, simplified: bool | None, restriction: Any, expected: ItemAccess
) -> None:
    jira.browse = [holder("anyone")]
    jira.projects["ABC"]["simplified"] = simplified
    assert await _access(jira, issuerestriction=restriction) == expected


async def test_groups_that_cannot_be_read_keep_their_stored_members(jira: FakeJira) -> None:
    jira.fail("group/member", 403)
    assert await _members(jira, PROJECT) == {}
    jira.browse = [holder("group", "g1"), holder("user", "uma")]
    assert await _members(jira, PROJECT) == {PROJECT: ["uma"]}
    for bad_role in ("x", "5", "6"):
        jira.browse = [holder("projectRole", bad_role)]
        jira.fail("project/10/role/5", 403)
        jira.reply("project/10/role/6", {})
        assert await _members(jira, PROJECT) == {}


async def test_deleted_groups_and_projects_admit_nobody(jira: FakeJira) -> None:
    del jira.groups["g1"]
    assert await _members(jira, PROJECT) == {PROJECT: []}
    jira.projects.clear()
    assert await _members(jira, PROJECT, LEVEL) == {PROJECT: [], LEVEL: []}


async def test_groups_are_read_once_per_run_and_connection(jira: FakeJira) -> None:
    async def names(credential: dict[str, Any]) -> list[str]:
        (group,) = await jira.adapter.fetch_group_members(
            group_ids=[PROJECT], decrypted_credential=credential
        )
        return [member.provider_id for member in group.members]

    theirs = {**CREDENTIAL, "connection_scope": "org-b:2"}
    assert await names(CREDENTIAL) == await names(CREDENTIAL) == ["ann", "bob"]
    assert jira.calls("group/member") == 1
    # Same token, other connection: it reads for itself and never gets what we remembered.
    jira.groups["g1"] = [person("eve")]
    assert await names(theirs) == ["eve"]
    assert await names(CREDENTIAL) == ["ann", "bob"]
    # The next run sees who left.
    await full_pass(jira)
    assert await names(CREDENTIAL) == ["eve"]


async def test_foreign_group_ids_are_ignored(jira: FakeJira) -> None:
    ids = [f"{OTHER_CLOUD}:project:10", "g1", f"{CLOUD}:project:x", f"{CLOUD}:project:10:role:5"]
    ids += [f"{PROJECT}:level:x", f"{PROJECT}:person:", f"{CLOUD}:other:10"]
    assert await _members(jira, *ids) == {}
    assert jira.requests == []


def test_group_ids_keep_accounts_with_colons() -> None:
    ref = GroupRef(CLOUD, "10", "21", "712020:abc")
    assert GroupRef.decode(ref.encode()) == ref
    assert GroupRef.decode(PROJECT) == GroupRef(CLOUD, "10")
    assert person_id({"accountType": "atlassian"}) is None
    assert person_id(None) is None


async def test_level_change_reaches_old_issues(jira: FakeJira) -> None:
    jira.levels = {"21": [holder("applicationRole")]}
    jira.browse = [holder("anyone")]
    jira.issues = [issue(1, **SECURED)]
    items, cursor = await full_pass(jira)
    assert items[0].access == ItemAccess.public()
    first = jira.queries[-1]
    jira.levels = {"21": [holder("group", "g1")]}
    items, _ = await delta(jira, cursor)
    assert items[0].access == _groups(LEVEL)
    assert jira.queries[-1][:50] == first[:50]


async def test_time_zone_that_cannot_be_read(jira: FakeJira) -> None:
    jira.fail("myself", 403)
    assert (await full_pass(jira))[0] == []
