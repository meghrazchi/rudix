"""HubSpot connector: errors, limits, safety, and who may read."""

from __future__ import annotations

import httpx
import pytest

from app.domains.connectors.providers.hubspot import client as client_module
from app.domains.connectors.providers.hubspot.client import HubSpotClient
from app.domains.connectors.schemas.access import AccessPrincipal
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)
from tests.test_connector_hubspot_fake import (
    CONNECTION,
    CREDENTIAL,
    ORG,
    FakeHubSpot,
    delta_pass,
    full_pass,
)


async def no_sleep(seconds: float) -> None:
    return None


def company() -> FakeHubSpot:
    fake = FakeHubSpot()
    fake.put("companies", 1, name="Acme", hubspot_owner_id="7")
    return fake


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (401, ConnectorAuthError),
        (403, ConnectorPermissionError),
        (429, ConnectorRateLimitError),
        (400, ConnectorContentError),
        (404, ConnectorContentError),
        (500, ConnectorProviderUnavailableError),
        (302, ConnectorProviderUnavailableError),
    ],
)
async def test_error_table(status: int, error: type[Exception]) -> None:
    fake = company()
    fake.overrides["/search"] = httpx.Response(
        status, json={}, headers={"Location": "https://evil.example/"}
    )

    with pytest.raises(error):
        await full_pass(fake.adapter(sleep=no_sleep), CREDENTIAL)

    assert {r.url.host for r in fake.requests} <= {"api.hubapi.com"}


@pytest.mark.parametrize(
    ("headers", "body", "wait"),
    [
        ({}, {"policyName": "DAILY"}, 3600),
        ({"X-HubSpot-RateLimit-Interval-Milliseconds": "10000"}, {}, 10),
        ({"Retry-After": "7"}, {}, 7),
        ({}, {"policyName": "SECONDLY"}, 1),
    ],
)
async def test_rate_limit_waits(headers: dict, body: dict, wait: int) -> None:
    fake = company()
    fake.overrides["/search"] = httpx.Response(429, json=body, headers=headers)

    with pytest.raises(ConnectorRateLimitError) as caught:
        await full_pass(fake.adapter(sleep=no_sleep), CREDENTIAL)

    assert caught.value.retry_after_seconds == wait


async def test_download_waits_out_a_short_limit_but_not_the_daily_one() -> None:
    fake = company()
    waits: list[float] = []
    answers = [httpx.Response(429, json={}), None]

    async def sleep(seconds: float) -> None:
        waits.append(seconds)

    def handle(request: httpx.Request) -> httpx.Response:
        return (answers.pop(0) if answers else None) or fake.handle(request)

    client = HubSpotClient(
        "placeholder", transport=httpx.MockTransport(handle), rate_limit_retries=1, sleep=sleep
    )
    await client.get("/crm/owners/2026-09")
    assert waits == [1]

    fake.overrides["/batch/read"] = httpx.Response(429, json={"policyName": "DAILY"})
    with pytest.raises(ConnectorRateLimitError):
        await fake.adapter(sleep=sleep).download_file_content(
            provider_item_id="companies:1", mime_type=None, decrypted_credential=CREDENTIAL
        )
    assert waits == [1]


async def test_network_failure_bad_json_and_oversized_answer(monkeypatch) -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no", request=request)

    with pytest.raises(ConnectorProviderUnavailableError):
        await HubSpotClient("placeholder", transport=httpx.MockTransport(refuse)).get("/x")

    fake = company()
    fake.overrides["/x"] = httpx.Response(200, content=b"<html>")
    with pytest.raises(ConnectorProviderUnavailableError):
        await HubSpotClient("placeholder", transport=httpx.MockTransport(fake.handle)).get("/x")

    monkeypatch.setattr(client_module, "MAX_RESPONSE_BYTES", 3)
    fake.overrides["/x"] = httpx.Response(200, json={"results": []})
    with pytest.raises(ConnectorContentError):
        await HubSpotClient("placeholder", transport=httpx.MockTransport(fake.handle)).get("/x")


async def test_missing_token_is_an_auth_error() -> None:
    with pytest.raises(ConnectorAuthError):
        await full_pass(company().adapter(), {})


@pytest.mark.parametrize(
    ("fragment", "response"),
    [
        ("/batch/read", httpx.Response(207, json={"results": [], "errors": [{"category": "X"}]})),
        ("/batch/read", httpx.Response(200, json={"results": [{"properties": {}}]})),
        (
            "/associations/",
            httpx.Response(
                200,
                json={
                    "results": [{"from": {"id": "1"}, "to": [], "paging": {"next": {"after": "1"}}}]
                },
            ),
        ),
    ],
)
async def test_partial_or_endless_answers_are_errors(
    fragment: str, response: httpx.Response
) -> None:
    fake = company()
    fake.overrides[fragment] = response

    with pytest.raises(ConnectorProviderUnavailableError):
        await full_pass(fake.adapter(), CREDENTIAL)


@pytest.mark.parametrize("token", ["0", None])
async def test_repeated_or_endless_list_tokens_are_errors(token: str | None) -> None:
    from app.domains.connectors.providers.hubspot.records import list_all

    count = iter(range(10_000))

    def handle(request: httpx.Request) -> httpx.Response:
        after = token or str(next(count))
        return httpx.Response(200, json={"results": [], "paging": {"next": {"after": after}}})

    client = HubSpotClient("placeholder", transport=httpx.MockTransport(handle))
    with pytest.raises(ConnectorProviderUnavailableError):
        await list_all(client, "/x", {})


async def test_archived_list_that_repeats_its_token_is_an_error() -> None:
    fake = company()
    adapter = fake.adapter()
    state = {"phase": "delta", "since": 0, "started": 1, "stage": "archived", "object": 0}
    fake.overrides["/companies"] = httpx.Response(
        200, json={"results": [], "paging": {"next": {"after": "5"}}}
    )

    with pytest.raises(ConnectorProviderUnavailableError):
        await delta_pass(adapter, CREDENTIAL, {**state, "after": "5"})


async def test_records_have_no_owner_name_without_the_owners_scope() -> None:
    fake = company()
    fake.overrides["/crm/owners/"] = httpx.Response(403, json={})

    download = await fake.adapter().download_file_content(
        provider_item_id="companies:1", mime_type=None, decrypted_credential=CREDENTIAL
    )

    assert download is not None and "Owner:" not in download[0].decode()


# -- access -------------------------------------------------------------------


def users(fake: FakeHubSpot) -> None:
    def admin(user_id: str, super_admin: bool = True) -> dict:
        return {"id": user_id, "email": f"u{user_id}@example.com", "superAdmin": super_admin}

    fake.settings_users = [admin("1"), admin("2"), admin("3"), admin("4"), admin("5", False)]
    for record_id, user_id, deactivated in (
        (901, "1", "false"),
        (902, "2", "true"),
        (903, "3", None),
        (905, "5", "false"),
    ):
        fake.objects["users"][record_id] = {
            "hs_internal_user_id": user_id,
            "hs_deactivated": deactivated,
        }
    fake.objects["users"][904] = {"hs_internal_user_id": "4"}  # status not reported
    fake.objects["users"][906] = {"hs_internal_user_id": None, "hs_deactivated": "false"}


async def members(fake: FakeHubSpot, group_ids: list[str] | None = None):
    return await fake.adapter().fetch_group_members(
        group_ids=group_ids or ["super_admins"], decrypted_credential=CREDENTIAL
    )


async def test_only_active_super_admins_read_records() -> None:
    fake = company()
    users(fake)
    items, _ = await full_pass(fake.adapter(), CREDENTIAL)
    access = items["companies:1"].access

    assert access is not None
    assert access.readers == (AccessPrincipal.group("super_admins"),)
    (group,) = await members(fake)
    # 2 is deactivated, 4 has no status, 5 is not an admin. An owner is not a reader.
    assert [m.provider_id for m in group.members] == ["1", "3"]
    assert group.members[0].email == "u1@example.com"

    fake.settings_users[0]["superAdmin"] = False
    (group,) = await members(fake)
    assert [m.provider_id for m in group.members] == ["3"]


async def test_group_members_fail_closed_or_stay() -> None:
    fake = company()
    users(fake)
    assert await members(fake, ["other"]) == []

    fake.overrides["/settings/users"] = httpx.Response(403, json={})
    (group,) = await members(fake)
    assert group.members == ()
    # A passing failure is raised: the engine then keeps the stored members.
    fake.overrides["/settings/users"] = httpx.Response(429, json={"policyName": "DAILY"})
    with pytest.raises(ConnectorRateLimitError):
        await members(fake)

    fake.overrides["/settings/users"] = httpx.Response(503, json={})
    with pytest.raises(ConnectorProviderUnavailableError):
        await members(fake)


@pytest.mark.parametrize("stage", ["records", "archived"])
async def test_delta_resumed_after_the_object_list_shrank(stage: str) -> None:
    state = {"phase": "delta", "since": 0, "started": 1, "stage": stage, "object": 2}
    credential = {**CREDENTIAL, "objects": ["companies"], "include_notes": False}

    changes, cursor = await delta_pass(company().adapter(), credential, {**state, "after_id": "0"})

    assert changes == []
    assert cursor == {"phase": "delta", "since": 1}


async def test_a_lost_cursor_asks_for_a_full_pass() -> None:
    page = (
        await company()
        .adapter()
        .delta_sync(
            organization_id=ORG,
            connection_id=CONNECTION,
            external_source_id=None,
            provider_source_id=None,
            decrypted_credential=CREDENTIAL,
            cursor={"token": "from-somewhere-else"},
            page_size=10,
        )
    )

    assert page.full_pass_needed and not page.has_more and page.items == []


async def test_delta_pages_are_bounded(monkeypatch) -> None:
    from app.domains.connectors.providers.hubspot import adapter as adapter_module

    monkeypatch.setattr(adapter_module, "MAX_DELTA_PAGES", 1)

    with pytest.raises(ConnectorProviderUnavailableError, match="did not end"):
        await delta_pass(company().adapter(), CREDENTIAL, {"phase": "delta", "since": 1})
