"""Salesforce connector: passes, text, access, and people."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from app.domains.connectors.providers.salesforce.access import (
    AccessSnapshot,
    Directory,
    GroupReference,
    group_people,
)
from app.domains.connectors.providers.salesforce.normalizer import field_text, html_to_text
from app.domains.connectors.providers.salesforce.plan import PlanField
from app.domains.connectors.schemas.access import ItemAccessMode
from app.domains.connectors.sdk.testing import run_adapter_contract_suite
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
)
from tests.test_connector_salesforce_support import (
    AGENT,
    ANN,
    BOB,
    CAT,
    CONNECTION,
    DAN,
    EXTRA,
    ORG,
    FakeOrg,
    article,
    call,
    case,
    credential,
    delta_pass,
    field,
    full_pass,
    sid,
    stamp,
)


@pytest.fixture
def org() -> FakeOrg:
    fake = FakeOrg()
    fake.rows["Case"] = [case(n) for n in range(1, 6)]
    return fake


def group_ids(item: Any) -> list[str]:
    """The group ids of an item without their object and digest."""
    return [reader.provider_id.split(":", 2)[2] for reader in item.access.readers]


async def text_of(org: FakeOrg, item: Any, secret: dict[str, Any]) -> str:
    answer = await org.adapter().download_file_content(
        provider_item_id=item.provider_item_id, mime_type=None, decrypted_credential=secret
    )
    assert answer is not None
    assert answer[1:] == ("record.txt", "text/plain")
    return answer[0].decode()


# -- passes ---------------------------------------------------------------------------


async def test_contract_suite(org: FakeOrg) -> None:
    await run_adapter_contract_suite(
        org.adapter(), organization_id=ORG, connection_id=CONNECTION, credential=credential()
    )


async def test_full_pass_reads_every_page_once(org: FakeOrg) -> None:
    items, cursor = await full_pass(org.adapter(), credential())
    assert [i.provider_item_id for i in items] == [f"Case:{sid('500', n)}" for n in range(1, 6)]
    first = items[0]
    assert first.title == "Case 00000001: Printer 1"
    assert first.item_type.value == "record"
    assert str(first.organization_id) == ORG
    assert first.source_url.endswith(f"/lightning/r/Case/{sid('500', 1)}/view")
    # The cursor the engine keeps starts a delta even though the pass is over.
    assert cursor["mode"] == "full"
    assert cursor["started_at"]


async def test_empty_org_still_leaves_a_start_time(org: FakeOrg) -> None:
    org.rows["Case"] = []
    items, cursor = await full_pass(org.adapter(), credential())
    assert items == []
    assert cursor["started_at"]


async def test_repeat_without_changes_gives_the_same_hashes(org: FakeOrg) -> None:
    first, _ = await full_pass(org.adapter(), credential())
    second, _ = await full_pass(org.adapter(), credential())
    assert [(i.content_hash, i.acl_hash) for i in first] == [
        (i.content_hash, i.acl_hash) for i in second
    ]


async def test_history_limits_cases_but_not_accounts(org: FakeOrg) -> None:
    org.describe["Account"] = {"label": "Account", "fields": [field("Name")]}
    org.object_permissions.append(("Account", AGENT, False))
    org.field_permissions.append(("Account.Name", AGENT))
    org.models["Account"] = "Read"
    old = {"Id": sid("001", 1), "SystemModstamp": stamp(900), "Name": "Acme"}
    org.rows["Account"] = [old]
    org.rows["Case"].append(case(9, days_ago=900))
    items, _ = await full_pass(org.adapter(), credential(objects=["account", "case"]))
    assert len([i for i in items if i.provider_item_id.startswith("Case")]) == 5
    assert [i.title for i in items if i.provider_item_id.startswith("Account")] == ["Acme"]
    everything, _ = await full_pass(org.adapter(), credential(history_months=0))
    assert len(everything) == 6


async def test_delta_reports_change_and_deletion_only(org: FakeOrg) -> None:
    adapter, secret = org.adapter(), credential()
    before, cursor = await full_pass(adapter, secret)
    nothing, cursor = await delta_pass(adapter, secret, cursor)
    assert nothing == []

    org.rows["Case"][1] = case(2, days_ago=0, Subject="Scanner")
    org.rows["Case"].pop(0)
    org.deleted["Case"] = [sid("500", 1)]
    changes, cursor = await delta_pass(adapter, secret, cursor)
    assert [(c.provider_item_id, c.is_deleted) for c in changes] == [
        (f"Case:{sid('500', 2)}", False),
        (f"Case:{sid('500', 1)}", True),
    ]
    assert changes[0].item.content_hash != before[1].content_hash
    assert cursor["mode"] == "done"
    assert cursor["plans"] == []


async def test_deletions_after_the_covered_time_are_asked_again(org: FakeOrg) -> None:
    adapter, secret = org.adapter(), credential()
    _, cursor = await full_pass(adapter, secret)
    org.covered = stamp(0.5)
    _, cursor = await delta_pass(adapter, secret, cursor)
    assert datetime.fromisoformat(cursor["deletions_until"]) == datetime.fromisoformat(org.covered)


async def test_deletion_gap_asks_for_a_full_resync(org: FakeOrg) -> None:
    adapter, secret = org.adapter(), credential()
    _, cursor = await full_pass(adapter, secret)
    org.earliest = stamp(0)
    with pytest.raises(ConnectorContentError, match="full resync"):
        await delta_pass(adapter, secret, cursor)
    late = {**cursor, "deletions_until": stamp(14)}
    with pytest.raises(ConnectorContentError, match="full resync"):
        await delta_pass(adapter, secret, late)
    org.earliest = ""
    with pytest.raises(ConnectorProviderUnavailableError):
        await delta_pass(adapter, secret, cursor)


async def test_access_is_read_again_daily(org: FakeOrg) -> None:
    adapter, secret = org.adapter(), credential()
    _, cursor = await full_pass(adapter, secret)
    old = {**cursor, "checked_at": stamp(1.1)}
    changes, cursor = await delta_pass(adapter, secret, old)
    assert len(changes) == 5
    assert datetime.fromisoformat(cursor["checked_at"]) > datetime.now(UTC) - timedelta(hours=1)
    assert (await delta_pass(adapter, secret, cursor))[0] == []


async def test_longer_history_reads_older_records(org: FakeOrg) -> None:
    org.rows["Case"].append(case(9, days_ago=500))
    adapter = org.adapter()
    _, cursor = await full_pass(adapter, credential())
    changes, longer = await delta_pass(adapter, credential(history_months=24), cursor)
    assert len(changes) == 6
    # A shorter history keeps what is stored, so its access stays up to date.
    _, shorter = await delta_pass(adapter, credential(history_months=1), longer)
    assert shorter["cutoff"] == longer["cutoff"]


async def test_object_no_longer_chosen_is_removed(org: FakeOrg) -> None:
    org.rows["Knowledge__kav"] = [article(1)]
    org.rows["Knowledge__ka"] = [{"Id": sid("kA0", 1), "SystemModstamp": stamp(1)}]
    adapter = org.adapter()
    _, cursor = await full_pass(adapter, credential(objects=["case", "knowledge"]))
    changes, _ = await delta_pass(adapter, credential(objects=["case"]), cursor)
    assert [(c.provider_item_id, c.is_deleted) for c in changes] == [
        (f"Knowledge__kav:{sid('kA0', 1)}:en_US", True)
    ]


async def test_paging_that_stands_still_raises(org: FakeOrg) -> None:
    adapter, secret = org.adapter(), credential()
    page = await adapter.list_items(**call({}, secret))
    stuck = {**(page.next_cursor or {}), "after": sid("500", 1)}
    org.rows["Case"] = [case(1)]
    org._records = lambda rows, soql: rows  # type: ignore[method-assign]
    with pytest.raises(ConnectorProviderUnavailableError, match="move on"):
        await adapter.list_items(**call(stuck, secret, page_size=1))


@pytest.mark.parametrize("change", [{"Id": None}, {"Id": "short"}, {"SystemModstamp": None}])
async def test_a_record_without_needed_values_raises(org: FakeOrg, change: Any) -> None:
    adapter, secret = org.adapter(), credential()
    page = await adapter.list_items(**call({}, secret))
    org._records = lambda rows, soql: [{**case(1), **change}]  # type: ignore[method-assign]
    with pytest.raises(ConnectorProviderUnavailableError):
        await adapter.list_items(**call(page.next_cursor or {}, secret))


# -- articles -------------------------------------------------------------------------


async def test_article_life(org: FakeOrg) -> None:
    parents = [{"Id": sid("kA0", n), "SystemModstamp": stamp(1)} for n in (1, 2)]
    org.rows["Knowledge__ka"] = parents
    org.rows["Knowledge__kav"] = [article(1), article(2), article(3, language="de")]
    org.rows["Knowledge__kav"][2]["KnowledgeArticleId"] = sid("kA0", 1)
    adapter, secret = org.adapter(), credential(objects=[])
    items, cursor = await full_pass(adapter, secret)
    first, second = f"Knowledge__kav:{sid('kA0', 1)}", f"Knowledge__kav:{sid('kA0', 2)}"
    assert {i.provider_item_id for i in items} == {
        f"{first}:en_US",
        f"{first}:de",
        f"{second}:en_US",
    }
    text = await text_of(org, items[0], secret)
    assert text == "Article 1\n\nTitle: Article 1\nAnswer__c: Turn it off\nand on\n"

    # A new version replaces the old one; the German text is unpublished; article 2 is deleted.
    org.rows["Knowledge__kav"] = [
        article(1, PublishStatus="Archived"),
        article(4, days_ago=0, KnowledgeArticleId=sid("kA0", 1), Title="Article 1b"),
    ]
    org.rows["Knowledge__ka"] = [{"Id": sid("kA0", 1), "SystemModstamp": stamp(0)}]
    org.deleted["Knowledge__ka"] = [sid("kA0", 2)]
    changes, _ = await delta_pass(adapter, secret, cursor)
    assert [(c.provider_item_id, c.is_deleted) for c in changes] == [
        (f"{first}:en_US", False),
        (f"{first}:de", True),
        (f"{second}:de", True),
        (f"{second}:en_US", True),
    ]


async def test_many_articles_are_checked_page_by_page(org: FakeOrg) -> None:
    numbers = range(1, 251)
    org.rows["Knowledge__ka"] = [{"Id": sid("kA0", n), "SystemModstamp": stamp(1)} for n in numbers]
    org.rows["Knowledge__kav"] = [article(1)]
    adapter, secret = org.adapter(), credential(objects=["knowledge"])
    _, cursor = await full_pass(adapter, secret)
    changes, _ = await delta_pass(adapter, secret, {**cursor, "checked_at": stamp(2)})
    gone = {c.provider_item_id for c in changes if c.is_deleted}
    assert gone == {f"Knowledge__kav:{sid('kA0', n)}:en_US" for n in numbers if n > 1}


async def test_article_deletions_are_not_asked_when_not_offered(org: FakeOrg) -> None:
    org.describe["Knowledge__ka"]["replicateable"] = False
    adapter, secret = org.adapter(), credential(objects=["knowledge"])
    _, cursor = await full_pass(adapter, secret)
    assert (await delta_pass(adapter, secret, cursor))[0] == []
    assert not any("/deleted" in request.url.path for request in org.requests)


@pytest.mark.parametrize(
    ("change", "known"),
    [
        ({}, True),
        ({"DataCategorySelections": {"totalSize": 0, "records": []}}, True),
        ({"DataCategorySelections": {"totalSize": 1, "records": [{}]}}, False),
        ({"IsVisibleInApp": False, "IsVisibleInPkb": True}, False),
        ({"IsVisibleInApp": None}, False),
    ],
)
async def test_article_access(org: FakeOrg, change: Any, known: bool) -> None:
    org.rows["Knowledge__kav"] = [article(1, **change)]
    items, _ = await full_pass(org.adapter(), credential(objects=["knowledge"]))
    if known:
        assert group_ids(items[0]) == ["readers"]
    else:
        assert items[0].access.mode is ItemAccessMode.unknown


@pytest.mark.parametrize("missing", ["relation", "flag", "sharing", "answer"])
async def test_article_access_that_cannot_be_read_is_unknown(org: FakeOrg, missing: str) -> None:
    org.rows["Knowledge__kav"] = [article(1)]
    if missing == "relation":
        org.describe["Knowledge__kav"]["childRelationships"] = None
    elif missing == "flag":
        org.describe["Knowledge__kav"]["fields"].pop()
        del org.rows["Knowledge__kav"][0]["IsVisibleInApp"]
    elif missing == "sharing":
        org.models["Knowledge__kav"] = "Private"
    else:
        del org.rows["Knowledge__kav"][0]["DataCategorySelections"]
    items, _ = await full_pass(org.adapter(), credential(objects=["knowledge"]))
    assert items[0].access.mode is ItemAccessMode.unknown


async def test_article_without_language_raises(org: FakeOrg) -> None:
    org.rows["Knowledge__kav"] = [article(1, language="x' OR Id != '")]
    with pytest.raises(ConnectorProviderUnavailableError):
        await full_pass(org.adapter(), credential(objects=["knowledge"]))


async def test_org_without_knowledge_says_so(org: FakeOrg) -> None:
    del org.describe["Knowledge__kav"]
    with pytest.raises(ConnectorContentError, match="Knowledge is not enabled"):
        await full_pass(org.adapter(), credential(objects=["knowledge"]))


# -- fields and text ------------------------------------------------------------------


async def test_only_fields_every_reader_may_see(org: FakeOrg) -> None:
    org.rows["Case"] = [case(1, Secret__c="hidden", Score__c=4.5, OwnerId=ANN)]
    secret = credential(
        extra_fields=["Case.Secret__c", "Case.Score__c", "Case.OwnerId", "Case.Missing__c"]
    )
    # Ann may see the field through a second permission set, Bob may not.
    org.assignments.append((ANN, EXTRA))
    org.field_permissions.append(("Case.Secret__c", EXTRA))
    adapter = org.adapter()
    items, cursor = await full_pass(adapter, secret)
    assert "hidden" not in await text_of(org, items[0], secret)
    page_queries = [q for q in org.queries if " FROM Case " in q]
    assert not any(n in q for q in page_queries for n in ("Secret__c", "Score__c", "OwnerId"))

    # Bob gets the permission: the record is read again although it did not change.
    org.assignments.append((BOB, EXTRA))
    changes, _ = await delta_pass(adapter, secret, cursor)
    assert "Secret__c: hidden" in await text_of(org, changes[0].item, secret)
    assert changes[0].item.access.digest() != items[0].access.digest()


async def test_hidden_title_is_not_shown(org: FakeOrg) -> None:
    org.field_permissions = []
    org.describe["Case"]["fields"][0]["permissionable"] = True
    items, _ = await full_pass(org.adapter(), credential())
    assert items[0].title == f"Case {sid('500', 1)}"


async def test_equal_labels_stay_apart(org: FakeOrg) -> None:
    fields = org.describe["Case"]["fields"]
    fields[1]["label"] = fields[2]["label"] = "State"
    org.rows["Case"] = [case(1)]
    items, _ = await full_pass(org.adapter(), credential())
    text = await text_of(org, items[0], credential())
    assert "State (Subject): Printer 1" in text
    assert "State (Status): New" in text


def test_values_as_text() -> None:
    plain = PlanField("A", "A", "string", False)
    many = PlanField("A", "A", "multipicklist", False)
    assert field_text(plain, None) is None
    assert field_text(plain, "") is None
    assert (field_text(plain, True), field_text(plain, False)) == ("Yes", "No")
    assert (field_text(plain, 5000.0), field_text(plain, 0.5)) == ("5000", "0.5")
    assert field_text(many, "Red;Blue") == "Red, Blue"


def test_html_to_text() -> None:
    page = (
        "<style>p{}</style><table><tr><td>A</td><td>B &amp; C</td></tr></table><script>x</script>"
    )
    assert html_to_text(page + "<b>D</b>") == "A B & C\nD"


async def test_text_comes_from_the_page_without_another_request(org: FakeOrg) -> None:
    adapter, secret = org.adapter(), credential()
    page = await adapter.list_items(**call({}, secret))
    page = await adapter.list_items(**call(page.next_cursor or {}, secret))
    sent = len(org.requests)
    wanted: dict[str, Any] = {"provider_item_id": page.items[0].provider_item_id}
    answer = await adapter.download_file_content(
        **wanted, mime_type=None, decrypted_credential=secret
    )
    assert answer is not None
    assert len(org.requests) == sent
    # Another connection never gets it from memory.
    other = credential(access_token="other-placeholder")
    await adapter.download_file_content(**wanted, mime_type=None, decrypted_credential=other)
    assert len(org.requests) > sent


async def test_memory_holds_few_connections(org: FakeOrg) -> None:
    adapter = org.adapter()
    for number in range(10):
        secret = credential(access_token=f"placeholder-{number}")
        page = await adapter.list_items(**call({}, secret))
        await adapter.list_items(**call(page.next_cursor or {}, secret))
    assert len(adapter._texts) == 8


async def test_text_of_missing_and_foreign_ids(org: FakeOrg) -> None:
    adapter = org.adapter()
    rest: dict[str, Any] = {"mime_type": None, "decrypted_credential": credential()}
    gone = f"Case:{sid('500', 99)}"
    assert await adapter.download_file_content(provider_item_id=gone, **rest) is None
    for bad in ("User:005000000000000001", f"Knowledge__kav:{sid('kA0', 1)}:x' OR"):
        with pytest.raises(ConnectorContentError, match="item id"):
            await adapter.download_file_content(provider_item_id=bad, **rest)


# -- record access and people -----------------------------------------------------------


def share(number: int, principal: str, level: str = "Read") -> dict[str, Any]:
    return {
        "CaseId": sid("500", number),
        "UserOrGroupId": principal,
        "CaseAccessLevel": level,
    }


async def members(org: FakeOrg, ids: list[str]) -> dict[str, dict[str, str | None]]:
    answer = await org.adapter().fetch_group_members(
        group_ids=ids, decrypted_credential=credential()
    )
    return {g.group_id: {m.provider_id: m.email for m in g.members} for g in answer}


async def test_open_object_is_for_its_readers_not_for_all(org: FakeOrg) -> None:
    org.assignments.append((CAT, EXTRA))
    items, _ = await full_pass(org.adapter(), credential())
    assert items[0].access.mode is ItemAccessMode.restricted
    readers = items[0].access.readers[0].provider_id
    # Bob's address is not confirmed; Cat has no permission for cases.
    assert await members(org, [readers]) == {readers: {ANN: "ann@example.com", BOB: None}}

    org.assignments.remove((BOB, AGENT))
    assert await members(org, [readers]) == {readers: {ANN: "ann@example.com"}}


async def test_private_records_use_the_share_rows(org: FakeOrg) -> None:
    org.models["Case"] = "None"
    team = sid("00G", 1)
    org.assignments += [(CAT, EXTRA)]
    org.object_permissions.append(("Case", EXTRA, True))
    org.field_permissions += [("Case.Subject", EXTRA), ("Case.Status", EXTRA)]
    org.tables["CaseShare"] = [
        share(1, ANN, "All"),
        share(1, team),
        share(1, BOB, "None"),
        share(1, sid("0XX", 1)),
        share(2, DAN),
    ]
    org.tables["Group"] = [{"Id": team, "Type": "Regular", "RelatedId": None}]
    org.tables["GroupMember"] = [
        {"GroupId": team, "UserOrGroupId": BOB},
        {"GroupId": team, "UserOrGroupId": DAN},
    ]
    items, _ = await full_pass(org.adapter(), credential())
    assert group_ids(items[0]) == [f"group:{team}", f"user:{ANN}", "viewall"]
    # A private record without any row: its access was not readable.
    assert items[2].access.mode is ItemAccessMode.unknown

    ids = [r.provider_id for item in items[:2] for r in item.access.readers]
    found = await members(org, ids)
    assert [set(found[i]) for i in ids[:3]] == [{BOB}, {ANN}, {CAT}]
    # Dan has a share row but no permission to read cases.
    assert found[f"{ids[1].rsplit(':', 1)[0]}:{DAN}"] == {}


async def test_unknown_sharing_model_is_unknown(org: FakeOrg) -> None:
    for model in ("ControlledByParent", "New"):
        org.models["Case"] = model
        items, _ = await full_pass(org.adapter(), credential())
        assert items[0].access.mode is ItemAccessMode.unknown
    org.models = {}
    items, _ = await full_pass(org.adapter(), credential())
    assert items[0].access.mode is ItemAccessMode.unknown


async def test_groups_of_changed_rules_and_foreign_groups_are_empty(org: FakeOrg) -> None:
    items, _ = await full_pass(org.adapter(), credential())
    readers = items[0].access.readers[0].provider_id
    org.models["Case"] = "None"
    assert await members(org, [readers, "nonsense"]) == {readers: {}, "nonsense": {}}
    foreign = f"User:{'0' * 16}:readers"
    assert await members(org, [foreign]) == {foreign: {}}
    assert await org.adapter().fetch_group_members(group_ids=[], decrypted_credential={}) == []


async def test_expired_and_unreadable_assignments(org: FakeOrg) -> None:
    org.assignments = [
        (ANN, {"PermissionSetId": AGENT, "ExpirationDate": stamp(1)}),
        (BOB, {"PermissionSetId": AGENT, "ExpirationDate": stamp(-1)}),
    ]
    items, _ = await full_pass(org.adapter(), credential())
    readers = items[0].access.readers[0].provider_id
    assert await members(org, [readers]) == {readers: {BOB: None}}
    org.assignments = []
    with pytest.raises(ConnectorPermissionError):
        await full_pass(org.adapter(), credential())


async def test_emails_stay_away_when_the_mark_is_not_readable(org: FakeOrg) -> None:
    items, _ = await full_pass(org.adapter(), credential())
    readers = items[0].access.readers[0].provider_id
    import httpx

    def refuse(request: httpx.Request) -> httpx.Response | None:
        if "TwoFactorMethodsInfo" in request.url.params.get("q", ""):
            return httpx.Response(400, json=[{"errorCode": "INVALID_TYPE"}])
        return None

    org.override = refuse
    assert await members(org, [readers]) == {readers: {ANN: None, BOB: None}}


async def test_roles_and_nested_groups(org: FakeOrg) -> None:
    org.models["Case"] = "Private"
    outer, inner, role, branch, everyone, other = (sid("00G", n) for n in range(1, 7))
    top, low = sid("00E", 1), sid("00E", 2)
    org.assignments += [(CAT, AGENT)]
    org.tables["User"][0]["UserRoleId"] = top
    org.tables["User"][1]["UserRoleId"] = low
    org.tables["UserRole"] = [
        {"Id": top, "ParentRoleId": None},
        {"Id": low, "ParentRoleId": top},
        {"Id": sid("00E", 3), "ParentRoleId": low},
    ]
    kinds = {
        outer: ("Regular", None),
        inner: ("Queue", None),
        role: ("Role", top),
        branch: ("RoleAndSubordinatesInternal", top),
        everyone: ("Organization", None),
        other: ("Territory", None),
    }
    org.tables["Group"] = [{"Id": i, "Type": t, "RelatedId": r} for i, (t, r) in kinds.items()]
    org.tables["GroupMember"] = [
        {"GroupId": outer, "UserOrGroupId": inner},
        # A loop must end.
        {"GroupId": inner, "UserOrGroupId": outer},
        {"GroupId": inner, "UserOrGroupId": CAT},
    ]
    org.tables["CaseShare"] = [share(1, group) for group in kinds]
    items, _ = await full_pass(org.adapter(), credential())
    ids = {r.provider_id.split(":")[-1]: r.provider_id for r in items[0].access.readers}
    found = await members(org, list(ids.values()))
    assert {g: set(found[ids[g]]) for g in kinds} == {
        outer: {CAT},
        inner: {CAT},
        role: {ANN},
        branch: {ANN, BOB},
        everyone: {ANN, BOB, CAT},
        other: set(),
    }


async def test_groups_nested_too_deep_add_nobody(org: FakeOrg) -> None:
    org.models["Case"] = "Private"
    chain = [sid("00G", n) for n in range(1, 30)]
    org.tables["Group"] = [{"Id": g, "Type": "Regular", "RelatedId": None} for g in chain]
    org.tables["GroupMember"] = [
        {"GroupId": a, "UserOrGroupId": b} for a, b in zip(chain, [*chain[1:], ANN], strict=True)
    ]
    org.tables["CaseShare"] = [share(1, chain[0])]
    items, _ = await full_pass(org.adapter(), credential())
    ids = [r.provider_id for r in items[0].access.readers if ":group:" in r.provider_id]
    assert await members(org, ids) == {ids[0]: {}}


def test_role_loops_end_and_closed_default_empties_readers() -> None:
    a, b = sid("00E", 1), sid("00E", 2)
    group = sid("00G", 1)
    directory = Directory(
        groups={group: ("RoleAndSubordinates", a)},
        role_users={b: {ANN}},
        child_roles={a: {b}, b: {a}},
    )
    assert directory.people(group) == {ANN}
    snapshot = AccessSnapshot(assignments={ANN: {AGENT}}, object_readers={"Case": {AGENT}})
    reference = GroupReference("Case", "0" * 16, "readers", None)
    assert group_people(reference, "private", snapshot, directory) == set()
    assert group_people(reference, "open", snapshot, directory) == {ANN}


# -- sources ----------------------------------------------------------------------------


async def test_discover_sources(org: FakeOrg) -> None:
    adapter = org.adapter()
    page = await adapter.discover_sources(decrypted_credential=credential())
    assert [s.provider_source_id for s in page.sources] == ["knowledge", "case"]
    page = await adapter.discover_sources(decrypted_credential=credential(), query=" CAS")
    assert [s.name for s in page.sources] == ["Case"]
    assert page.next_cursor is None


async def test_a_chosen_source_replaces_the_setting(org: FakeOrg) -> None:
    arguments = call({}, credential(objects=["knowledge"]))
    page = await org.adapter().list_items(**{**arguments, "provider_source_id": "case"})
    assert [plan["name"] for plan in (page.next_cursor or {})["plans"]] == ["Case"]
