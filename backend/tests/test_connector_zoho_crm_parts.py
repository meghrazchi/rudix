"""Zoho CRM connector: settings, answers of the service, rights, and texts."""

from __future__ import annotations

import time
from dataclasses import replace
from decimal import Decimal
from typing import Any

import httpx
import pytest

from app.domains.connectors.providers.zoho_crm import client as client_module
from app.domains.connectors.providers.zoho_crm import facts as facts_module
from app.domains.connectors.providers.zoho_crm.access import (
    FIELD_BITS,
    People,
    User,
    group_members,
    record_access,
)
from app.domains.connectors.providers.zoho_crm.client import (
    ZohoClient,
    ZohoRequestError,
    ZohoTooLargeError,
)
from app.domains.connectors.providers.zoho_crm.config import ZohoConfig
from app.domains.connectors.providers.zoho_crm.facts import Facts, load_facts
from app.domains.connectors.providers.zoho_crm.normalizer import (
    EPOCH,
    long_text,
    parse_time,
    record_text,
    short_text,
)
from app.domains.connectors.providers.zoho_crm.registration import DATA_CENTERS
from app.domains.connectors.schemas.access import ItemAccessMode
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)
from tests.test_connector_zoho_crm import Fake, error, fake

__all__ = ["fake"]
CREDENTIAL = {
    "access_token": "placeholder-token",
    "zoho_domain": "zoho.eu",
    "api_domain": "https://www.zohoapis.eu",
}


# -- settings ----------------------------------------------------------------------------------


def test_every_data_center_has_its_own_address() -> None:
    for name, (origin, _) in DATA_CENTERS.items():
        config = ZohoConfig.parse({**CREDENTIAL, "zoho_domain": name, "api_domain": origin})
        assert config.origin == origin
    assert config.modules == ("Deals", "Accounts", "Leads", "Solutions")
    assert "placeholder" not in repr(config)


@pytest.mark.parametrize(
    ("changes", "kind"),
    [
        ({"access_token": " "}, ConnectorAuthError),
        ({"zoho_domain": "zoho.evil.test"}, ConnectorAuthError),
        ({"zoho_domain": None}, ConnectorAuthError),
        ({"api_domain": None}, ConnectorAuthError),
        ({"api_domain": "https://www.zohoapis.com"}, ConnectorAuthError),
        ({"api_domain": "https://www.zohoapis.eu.evil.test"}, ConnectorAuthError),
        ({"api_domain": "http://www.zohoapis.eu"}, ConnectorAuthError),
        ({"api_domain": "https://www.zohoapis.eu@evil.test"}, ConnectorAuthError),
        ({"objects": ["emails"]}, ConnectorContentError),
        ({"objects": "deals"}, ConnectorContentError),
    ],
)
def test_bad_settings(changes: dict[str, Any], kind: type[Exception]) -> None:
    with pytest.raises(kind) as caught:
        ZohoConfig.parse({**CREDENTIAL, **changes})
    assert "evil" not in str(caught.value)


def test_memory_is_apart_for_another_sign_in_or_choice() -> None:
    keys = {
        ZohoConfig.parse({**CREDENTIAL, **changes}).memory_key
        for changes in (
            {},
            {"access_token": "other"},
            {"include_notes": False},
            {"objects": ["leads"]},
        )
    }
    assert len(keys) == 4


# -- answers -----------------------------------------------------------------------------------


def client_for(*answers: httpx.Response | Exception) -> tuple[ZohoClient, list[float]]:
    left, waits = list(answers), []

    def handle(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "www.zohoapis.eu"
        assert request.headers["authorization"] == "Zoho-oauthtoken placeholder"
        answer = left.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    async def sleep(seconds: float) -> None:
        waits.append(seconds)

    transport = httpx.MockTransport(handle)
    client = ZohoClient("https://www.zohoapis.eu", "placeholder", transport=transport, sleep=sleep)
    return client, waits


@pytest.mark.parametrize(
    ("answer", "kind"),
    [
        (error(401, "INVALID_TOKEN"), ConnectorAuthError),
        (error(401, "OAUTH_SCOPE_MISMATCH"), ConnectorAuthError),
        (error(403, "NO_PERMISSION"), ConnectorPermissionError),
        (error(400, "AUTHORIZATION_FAILED"), ConnectorPermissionError),
        (error(400, "INVALID_DATA"), ZohoRequestError),
        (error(404, "INVALID_URL_PATTERN"), ZohoRequestError),
        (httpx.Response(400, content=b"no json"), ZohoRequestError),
        (httpx.Response(400, content=b"x" * 70_000), ZohoRequestError),
        (error(500, "INTERNAL_ERROR"), ConnectorProviderUnavailableError),
        (
            httpx.Response(302, headers={"location": "https://evil.test"}),
            ConnectorProviderUnavailableError,
        ),
        (httpx.Response(200, content=b""), ConnectorProviderUnavailableError),
        (httpx.Response(200, json=[1]), ConnectorProviderUnavailableError),
        (httpx.ReadTimeout("simulated"), ConnectorProviderUnavailableError),
    ],
)
async def test_errors(answer: httpx.Response | Exception, kind: type[Exception]) -> None:
    client, _ = client_for(answer)
    with pytest.raises(kind) as caught:
        await client.get("/org")
    assert "placeholder" not in str(caught.value)
    if isinstance(caught.value, ZohoRequestError):
        assert caught.value.code in ("INVALID_DATA", "INVALID_URL_PATTERN", "")


async def test_nothing_and_large_answers(monkeypatch: pytest.MonkeyPatch) -> None:
    client, _ = client_for(httpx.Response(204), httpx.Response(304))
    assert await client.get("/Deals") is None
    assert await client.get("/Deals", since="2026-01-01T00:00:00+00:00") is None
    monkeypatch.setattr(client_module, "MAX_RESPONSE_BYTES", 3)
    client, _ = client_for(httpx.Response(200, content=b"1234"))
    with pytest.raises(ZohoTooLargeError):
        await client.get("/Deals")


async def test_short_waits_are_waited_out() -> None:
    fine = httpx.Response(200, json={"data": []})
    busy = error(429, "TOO_MANY_REQUESTS")
    named = httpx.Response(429, headers={"retry-after": "2"}, json={})
    client, waits = client_for(busy, named, fine)
    assert await client.get("/Deals") == {"data": []}
    assert waits == [5, 2]
    client, waits = client_for(*[error(429, "TOO_MANY_REQUESTS") for _ in range(4)])
    with pytest.raises(ConnectorRateLimitError):
        await client.get("/Deals")
    assert len(waits) == 3


async def test_a_used_up_day_waits_an_hour() -> None:
    empty = httpx.Response(429, headers={"x-api-credits-remaining": "0", "retry-after": "1"})
    for answer in (error(429, "LIMIT_REACHED"), empty):
        client, waits = client_for(answer)
        with pytest.raises(ConnectorRateLimitError) as caught:
            await client.get("/Deals")
        assert caught.value.retry_after_seconds == 3600 and not waits


async def test_the_last_credits_are_left_to_others() -> None:
    def left(number: str) -> httpx.Response:
        return httpx.Response(204, headers={"X-API-CREDITS-REMAINING": number})

    client, _ = client_for(left("500"), left("many"), left("499"))
    for _ in range(3):
        await client.get("/Deals")
    with pytest.raises(ConnectorRateLimitError) as caught:
        await client.get("/Deals")
    assert caught.value.retry_after_seconds == 3600


# -- rights ------------------------------------------------------------------------------------


def people(**changes: Any) -> People:
    values: dict[str, Any] = {
        "users": {
            "1": User("vera@example.test", "p1", "ceo", True),
            "2": User("olga@example.test", "p1", "rep", False),
            "3": User(None, "p1", "rep", False),
            "4": User("mia@example.test", "p1", "head", False),
            "5": User("ivan@example.test", "p2", "ceo", False),
        },
        "roles": {"ceo": None, "head": "ceo", "rep": "head"},
        "by_role": True,
        "viewers": {"Deals": frozenset({"p1"}), "Leads": frozenset({"p1", "p2"})},
        "sharing": {"Deals": "private", "Leads": "public_read_only", "Accounts": "new_kind"},
    }
    found = People(**{**values, "org": "9", **changes})
    every = {
        module: {profile: frozenset(FIELD_BITS[module]) for profile in ("p1", "p2")}
        for module in ("Deals", "Leads", "Accounts")
    }
    return found if "sees" in changes else replace(found, sees=every)


def member_ids(group_id: str, found: People) -> list[str]:
    return [member.provider_id for member in group_members(group_id, found).members]


def test_a_private_record() -> None:
    access = record_access("Deals", {"id": "2"}, people(), {"Notes", "Currency"})
    assert [reader.provider_id for reader in access.readers] == ["9:Deals:5:owner:2"]
    # Not the colleague in the same role, and not a person whose profile lacks the module.
    assert member_ids("9:Deals:0:owner:2", people()) == ["1", "2", "4"]
    assert member_ids("9:Deals:0:owner:4", people()) == ["1", "4"]
    # The API does not name the managers of a reporting hierarchy.
    assert member_ids("9:Deals:0:owner:2", people(by_role=False)) == ["1", "2"]
    # The owner left: administrators only.
    assert member_ids("9:Deals:0:owner:9", people()) == ["1"]
    circle = {"rep": "head", "head": "ceo", "ceo": "head"}
    assert member_ids("9:Deals:0:owner:2", people(roles=circle)) == ["1", "2", "4"]


def test_a_public_module() -> None:
    access = record_access("Leads", None, people(), ())
    assert [reader.provider_id for reader in access.readers] == ["9:Leads:0:all"]
    assert member_ids("9:Leads:0:all", people()) == ["1", "2", "3", "4", "5"]
    # The default was closed after the item was stored: nobody until it is listed again.
    assert member_ids("9:Leads:0:all", people(sharing={"Leads": "private"})) == []


def test_what_is_not_known_stays_closed() -> None:
    for module, owner in (
        ("Accounts", {"id": "2"}),
        ("Solutions", {"id": "2"}),
        ("Deals", None),
        ("Deals", {"id": 2}),
        ("Deals", {"id": "2:x"}),
    ):
        assert record_access(module, owner, people(), ()).mode is ItemAccessMode.unknown
    for group in (
        "Deals",
        "9:Deals:0:owner:",
        "everyone",
        "Leads:all",
        "9:Solutions:0:all",
        # Another organization, fields that are not known here, a default that is not known.
        "8:Leads:0:all",
        "9:Leads:ffffffffffffffff:all",
        "9:Accounts:0:owner:2",
    ):
        assert member_ids(group, people()) == [], group
    # The module cannot be read, or a field of the text is hidden from the profile.
    assert member_ids("9:Leads:0:all", people(sees={})) == []
    seen = {"Leads": {"p1": frozenset({"Notes"}), "p2": frozenset()}}
    assert member_ids("9:Leads:1:all", people(sees=seen)) == ["1", "2", "3", "4"]
    assert member_ids("9:Leads:2:all", people(sees=seen)) == []


def test_the_order_of_fields_never_changes() -> None:
    """Groups are stored with these positions; new fields go to the end."""
    assert FIELD_BITS["Deals"][:4] == ("Notes", "Deal_Name", "Currency", "Amount")
    assert all(len(names) <= 64 for names in FIELD_BITS.values())


async def facts_of(fake: Fake) -> Facts:
    config = ZohoConfig.parse(fake.credential)
    client = ZohoClient(config.origin, config.token, transport=fake.adapter._transport)
    return await load_facts(client, config)


async def test_only_an_administrator_may_connect(fake: Fake) -> None:
    fake.on(
        "/users",
        lambda request: (
            httpx.Response(200, json={"users": [{"id": "1002"}]})
            if request.url.params["type"] == "CurrentUser"
            else None
        ),
    )
    with pytest.raises(ConnectorPermissionError, match="administrator"):
        await facts_of(fake)


async def test_users_that_do_not_count(fake: Fake) -> None:
    rows = [
        {"id": "1", "status": "active", "confirm": True, "profile": {"id": "501"}},
        {"id": "2", "status": "inactive", "confirm": True, "profile": {"id": "501"}},
        {"id": "3", "status": "active", "confirm": False, "profile": {"id": "501"}},
        {"id": "4", "status": "active", "profile": {"id": "501"}},
        {"id": None, "status": "active", "confirm": True},
        {"id": "6", "status": "active", "confirm": True, "email": "a@example.test"},
    ]
    pages = {"1": (rows[:3], True), "2": (rows[3:], False)}

    def users(request: httpx.Request) -> httpx.Response | None:
        if request.url.params["type"] != "ActiveConfirmedUsers":
            return None
        found, more = pages[request.url.params["page"]]
        return httpx.Response(200, json={"users": found, "info": {"more_records": more}})

    fake.on("/users", users)
    facts = await facts_of(fake)
    assert set(facts.people.users) == {"1", "6"}
    # Without a readable profile nothing may be seen.
    assert set(facts.people.may_view("Deals")) == {"1"}


async def test_a_user_list_without_end(fake: Fake, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(facts_module, "MAX_USER_PAGES", 2)
    body = {"users": [{"id": "1001"}], "info": {"more_records": True}}
    fake.on("/users", httpx.Response(200, json=body))
    with pytest.raises(ConnectorProviderUnavailableError):
        await facts_of(fake)


async def test_the_organization_must_have_a_number(fake: Fake) -> None:
    for body in ({"org": []}, {"org": [{"zgid": "x/y"}]}, {"nothing": 1}):
        fake.on("/org", httpx.Response(200, json=body))
        with pytest.raises(ConnectorProviderUnavailableError):
            await facts_of(fake)
    fake.on("/org", httpx.Response(200, json={"org": [{"zgid": "77"}]}))
    facts = await facts_of(fake)
    assert not facts.people.by_role and facts.currency == ""


async def test_profiles(fake: Fake) -> None:
    def view(module: str, enabled: Any) -> dict[str, Any]:
        return {"module": module, "name": f"Crm_Implied_View_{module}", "enabled": enabled}

    def profile(key: str, **more: Any) -> httpx.Response:
        return httpx.Response(200, json={"profiles": [{"id": key, **more}]})

    everything = [view("Deals", True), view("Notes", True)]
    fake.on("/settings/profiles/501", profile("501", permissions_details=[*everything, "x"]))
    fake.on(
        "/settings/profiles/502",
        profile("502", type="lite_profile", permissions_details=everything),
    )
    fake.on("/settings/profiles/503", error(400, "INVALID_DATA"))
    viewers = (await facts_of(fake)).people.viewers
    assert viewers["Deals"] == viewers["Notes"] == {"501"}
    assert viewers["Leads"] == frozenset()
    # A profile that says nothing about notes shows them; an unclear one about deals does not.
    fake.on("/settings/profiles/501", profile("501", permissions_details=[view("Deals", None)]))
    fake.on("/settings/profiles/502", profile("502"))
    viewers = (await facts_of(fake)).people.viewers
    assert viewers["Deals"] == frozenset() and viewers["Notes"] == {"501", "502"}


async def test_notes_that_a_profile_hides_are_left_out(fake: Fake) -> None:
    assert (await facts_of(fake)).noted == {"Deals", "Accounts", "Leads", "Solutions"}
    # Ivan's profile sees accounts and solutions only.
    fake.service.profiles["503"].discard("Notes")
    assert (await facts_of(fake)).noted == {"Deals", "Leads"}


async def test_hidden_fields_and_linked_names(fake: Fake) -> None:
    before = await facts_of(fake)
    assert "Amount" in before.columns["Deals"] and "Account_Name" in before.columns["Deals"]
    assert "Contact_Name" not in before.columns["Deals"]
    fake.service.hidden_fields = {"Amount": {"502"}, "Stage": {"503"}, "Deal_Name": {"502"}}
    after = await facts_of(fake)
    assert "Amount" not in after.columns["Deals"]
    # A profile without access to deals takes nothing away from them.
    assert "Stage" in after.columns["Deals"]
    assert after.fingerprint != before.fingerprint
    text = (await fake.download(fake.service.first))[0].decode()
    assert "1234567" not in text and "Big order" not in text
    fake.service.sharing["Accounts"] = "private"
    assert "Account_Name" not in (await facts_of(fake)).columns["Deals"]


async def test_fields_without_profiles_are_left_out(fake: Fake) -> None:
    rows = [{"api_name": "Deal_Name", "profiles": None}, {"api_name": "Amount"}]
    fake.on("/settings/fields", httpx.Response(200, json={"fields": rows}))
    assert (await facts_of(fake)).columns["Deals"] == frozenset()


async def test_sharing_without_a_module(fake: Fake) -> None:
    rows = [{"share_type": "public"}, {"module": {"api_name": "Deals"}}]
    fake.on("/settings/data_sharing", httpx.Response(200, json={"data_sharing": rows}))
    found = (await facts_of(fake)).people
    assert record_access("Deals", {"id": "1002"}, found, ()).mode is ItemAccessMode.unknown


# -- texts ---------------------------------------------------------------------------------------


def test_times() -> None:
    assert parse_time("2026-01-01T12:00:00+02:00").hour == 10
    assert parse_time("2026-01-01T12:00:00").hour == 12
    for bad in (None, 5, "soon", "0001-01-01T00:00:00+14:00"):
        assert parse_time(bad) == EPOCH


def test_values() -> None:
    assert short_text(Decimal("12345678901234567890.123400")) == "12345678901234567890.123400"
    assert short_text(12345678901234567890) == "12345678901234567890"
    # Never written out: a short number can stand for gigabytes of zeros.
    assert short_text(Decimal("1E+999999999")) == "1E+999999999"
    assert short_text(Decimal("NaN")) == "NaN"
    assert short_text({"name": " A\n B ", "id": "1"}) == "A B"
    assert short_text(True) is short_text([1]) is short_text(" ") is None


def test_long_texts() -> None:
    assert long_text(None) == ""
    assert long_text("a < b\n  and c > d") == "a < b\n  and c > d"
    assert long_text("<div>Hello&nbsp;<b>you</b><br>and<p>me</p></div>") == "Hello you\nand\nme"
    assert long_text("crm[user#123#456]crm please call") == " please call"
    assert len(long_text("<" * 200_000)) == 200_000


def test_a_text_with_and_without_names() -> None:
    row = {
        "id": "7",
        "Deal_Name": "Big",
        "Amount": Decimal("10.50"),
        "Currency": "USD",
        "Description": "  ",
    }
    notes = [
        {
            "id": "2",
            "Note_Title": "Call",
            "Note_Content": "later",
            "Owner": {"name": "Olga"},
            "Created_Time": "2026-01-02T00:00:00+00:00",
        },
        {"id": "1", "Note_Content": "first", "Created_Time": "2026-01-01T00:00:00+00:00"},
    ]
    names = frozenset({"Deal_Name", "Amount", "Currency", "Description"})
    text = record_text("Deals", row, notes, columns=names, currency="EUR")
    assert text == (
        "Big\n\nType: Deal\nAmount: 10.50 USD\n\n"
        "Note (2026-01-01 00:00 UTC):\nfirst\n\nOlga (2026-01-02 00:00 UTC):\nCall\nlater\n"
    )
    closed = record_text("Deals", row, [], columns=frozenset({"Amount"}), currency="")
    assert closed == "Deal 7\n\nType: Deal\nAmount: 10.50\n"


def test_half_a_character_does_not_end_a_run() -> None:
    row = {"id": "7", "Deal_Name": "Big \ud83d", "Description": "cut \ud83d"}
    names = frozenset({"Deal_Name", "Description"})
    text = record_text("Deals", row, [], columns=names, currency="")
    assert text.startswith("Big ?\n") and "cut ?" in text


def test_hostile_texts_stay_fast() -> None:
    started = time.process_time()
    for part in ("<div", "<!--", "<a b='", "&", "crm[user#", " ", "</p", "<p>"):
        long_text("<p>" + part * (64_000 // len(part)))
        short_text(part * (64_000 // len(part)))
    assert time.process_time() - started < 5
