"""Bad days: outages, limits, unreadable answers, lost sign-ins, and strange lists.

Nothing may be lost, shown to the wrong people, or run forever, and the next sync after the
trouble must end with exactly what the provider has.
"""

from __future__ import annotations

import re

import pytest

from app.models.enums import ConnectorConnectionStatus
from tests.connector_simulation.gaps import expected_failure
from tests.connector_simulation.registry import SIMULATIONS
from tests.connector_simulation.service import PUBLIC, UNKNOWN, Arrives, Service
from tests.connector_simulation.wire import Answer, Call, Clock, Fault, fault_reply
from tests.connector_simulation.world import Tenant, World

ALL = sorted(SIMULATIONS)
OUTAGES = ("500", "503", "timeout", "refused", "broken", "cut_off", "html")
pytestmark = pytest.mark.timeout(60)


def supporting(scenario: str) -> list[str]:
    return [key for key in ALL if scenario not in SIMULATIONS[key].unsupported]


def on_list(service: Service) -> object:
    return lambda call: service.route_name(call) == service.main_route


def on_route(service: Service, name: str) -> object:
    return lambda call: service.route_name(call) == name


async def recovers(world: World, tenant: Tenant, *, full: bool = False) -> None:
    await world.recover(tenant)
    if full or tenant.service.arrives["new"] is Arrives.full:
        await world.sync_ok(tenant, full=True)
    await world.check(tenant)


async def nothing_leaks(world: World, tenant: Tenant) -> None:
    """While a source is in trouble an item may be closed, never more open than there."""
    for item_id, have in (await world.held(tenant)).items():
        want = tenant.service.expected.get(item_id)
        if want is None or have.readers == UNKNOWN or want.readers == PUBLIC:
            continue
        assert isinstance(have.readers, frozenset), f"{item_id} became public"
        assert have.readers <= set(want.readers), f"{item_id} is open to more people"


@pytest.mark.parametrize("kind", OUTAGES)
@pytest.mark.parametrize("key", ALL)
async def test_outage(world: World, key: str, kind: str) -> None:
    service = SIMULATIONS[key]("alpha")
    tenant = await world.connect(service)
    fault = Fault(fault_reply(kind), on_list(service))
    world.internet.faults = [fault]
    await world.sync(tenant)
    assert fault.hits == 1
    await recovers(world, tenant)

    before = set(service.expected)
    service.new()
    world.internet.faults = [Fault(fault_reply(kind), service.is_signed_in)]
    result = await world.sync(tenant)
    assert before <= set(await world.held(tenant)), "an outage removed items"
    if result.status == "failed":
        assert "<html" not in result.error_message
        connection = await world.connection(tenant)
        assert connection.status == ConnectorConnectionStatus.active.value
    await recovers(world, tenant)


@pytest.mark.parametrize("key", [expected_failure("one_outage", key) for key in ALL])
async def test_one_outage_does_not_fail_the_run(world: World, key: str) -> None:
    service = SIMULATIONS[key]("alpha")
    tenant = await world.connect(service)
    world.internet.faults = [Fault(fault_reply("503"), on_list(service))]
    await world.sync_ok(tenant)
    await world.check(tenant)


@pytest.mark.parametrize("trouble", ["503", "limit"])
@pytest.mark.parametrize("key", ALL)
async def test_trouble_at_every_kind_of_call(world: World, key: str, trouble: str) -> None:
    """Each documented call the sync uses fails once, with something new to download."""
    service = SIMULATIONS[key]("alpha")
    tenant = await world.connect(service)
    await world.sync_ok(tenant)
    used = {service.route_name(call) for call in world.internet.calls} - {""}
    assert service.main_route in used
    for name in sorted(used):
        service.add_item(f"New for {name}", service.own(f"text for {name}"))

        def reply(call: Call, clock: Clock) -> Answer:
            return (
                service.rate_limited(2) if trouble == "limit" else fault_reply("503")(call, clock)
            )

        world.internet.faults = [Fault(reply, on_route(service, name))]
        await world.sync(tenant, full=True)
        await nothing_leaks(world, tenant)
    world.internet.faults = []
    await recovers(world, tenant, full=True)


@pytest.mark.parametrize("key", supporting("short_limit"))
async def test_short_limit_is_waited_out(world: World, key: str) -> None:
    service = SIMULATIONS[key]("alpha")
    tenant = await world.connect(service)
    fault = Fault(lambda call, clock: service.rate_limited(4), on_list(service), times=2)
    fault.times += service.refusals - 1
    world.internet.faults = [fault]
    run_id = await world.queue(tenant)
    result = await world.work(tenant, run_id)
    assert (result.status, result.requeue_after_seconds) == ("completed", None)
    assert fault.hits == fault.times
    assert 8 <= world.internet.clock.ahead <= 20, "it waited another time than asked"
    await world.check(tenant)


@pytest.mark.parametrize("key", supporting("rate_limit"))
async def test_long_limit_puts_the_run_off(world: World, key: str) -> None:
    service = SIMULATIONS[key]("alpha")
    tenant = await world.connect(service)
    world.internet.faults = [
        Fault(
            lambda call, clock: service.rate_limited(1800),
            on_list(service),
            times=service.refusals,
        )
    ]
    run_id = await world.queue(tenant)
    result = await world.work(tenant, run_id)
    assert result.requeue_after_seconds is not None
    assert 0 <= result.requeue_after_seconds - service.long_wait <= 10
    assert world.internet.clock.ahead < 60, "the worker waited instead of the queue"
    result = await world.work(tenant, run_id)
    assert result.status == "completed", result.error_message
    await world.check(tenant)


# -- sign-in -------------------------------------------------------------------------------------


@pytest.mark.parametrize("key", supporting("refresh"))
async def test_expired_token_is_refreshed_once(world: World, key: str) -> None:
    service = SIMULATIONS[key]("alpha")
    tenant = await world.connect(service)

    def expire(call: Call, clock: Clock) -> Answer:
        service.auth.expire()
        return service.unauthorized()

    world.internet.faults = [Fault(expire, on_list(service))]
    await world.sync_ok(tenant)
    assert service.auth.refreshes == 1
    await world.check(tenant)

    service.new()
    service.auth.expire()
    await world.sync_ok(tenant, full=service.arrives["new"] is Arrives.full)
    assert service.auth.refreshes == 2
    await world.check(tenant)


@pytest.mark.parametrize("key", supporting("refresh"))
async def test_token_about_to_expire_is_refreshed_first(world: World, key: str) -> None:
    service = SIMULATIONS[key]("alpha")
    if service.sign_in.expires_in is None:
        pytest.skip("the provider does not say when a token expires")
    service.auth.lifetime = 30
    tenant = await world.connect(service)
    old, before = service.auth.access, len(world.internet.calls)
    await world.sync_ok(tenant)
    assert service.auth.refreshes == 1
    api_calls = [c for c in world.internet.calls[before:] if service.route_name(c)]
    assert not any(old in call.headers.get("authorization", "") for call in api_calls)


@pytest.mark.parametrize("key", ALL)
async def test_revoked_access_asks_to_sign_in(world: World, key: str) -> None:
    service = SIMULATIONS[key]("alpha")
    tenant = await world.connect(service)
    await world.sync_ok(tenant)
    before = await world.held(tenant)
    service.auth.end_access()
    result = await world.sync(tenant)
    assert result.status == "failed"
    run = await world.run_row(result.sync_run_id)
    assert run.error_details_json["code"] == "auth_error"
    message = run.error_message or ""
    assert re.search(r"sign|connect again|token|authori[sz]|credential", message, re.I), message
    connection = await world.connection(tenant)
    assert connection.status == ConnectorConnectionStatus.error.value
    assert await world.held(tenant) == before

    await world.sign_in_again(tenant)
    service.new()
    await world.sync_ok(tenant, full=service.arrives["new"] is Arrives.full)
    await world.check(tenant)


# -- strange lists --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "key", [expected_failure("endless_pages", key) for key in supporting("endless_pages")]
)
async def test_endless_pages_end(world: World, key: str) -> None:
    service = SIMULATIONS[key]("alpha")
    tenant = await world.connect(service)
    service.paging.quirk = "endless"
    await world.sync(tenant)
    assert service.paging.quirk_used
    service.paging.quirk = ""
    await recovers(world, tenant, full=True)


@pytest.mark.parametrize("quirk", ["empty_page", "repeated_item"])
@pytest.mark.parametrize("key", ALL)
async def test_strange_page(world: World, key: str, quirk: str) -> None:
    service = SIMULATIONS[key]("alpha")
    if quirk in service.unsupported:
        pytest.skip(service.unsupported[quirk])
    tenant = await world.connect(service)
    service.paging.quirk = quirk
    await world.sync_ok(tenant)
    assert service.paging.quirk_used
    await world.check(tenant)
    documents = [item for item in service.expected.values() if item.has_document]
    assert len(world.storage) == len(documents), "a repeated item was stored twice"


@pytest.mark.parametrize("key", supporting("odd_item"))
async def test_one_bad_item_does_not_stop_the_rest(world: World, key: str) -> None:
    service = SIMULATIONS[key]("alpha")
    service.add_odd()
    tenant = await world.connect(service)
    await world.sync_ok(tenant)
    await world.check(tenant)
    service.new()
    await world.sync_ok(tenant, full=service.arrives["new"] is Arrives.full)
    await world.check(tenant)


@pytest.mark.parametrize("key", ALL)
async def test_missing_optional_fields(world: World, key: str) -> None:
    service = SIMULATIONS[key]("alpha")
    service.add_sparse()
    tenant = await world.connect(service)
    await world.sync_ok(tenant)
    await world.check(tenant)


NAMES = (
    "تقرير الميزانية السنوية",
    "گزارش سالانهٔ منابع انسانی",
    "Plan 🚀 für Größe & Maß",
    "Long " + "name " * 30 + "end",
)


@pytest.mark.parametrize("key", ALL)
async def test_names_and_texts_of_the_world(world: World, key: str) -> None:
    service = SIMULATIONS[key]("alpha")
    service.add_item(NAMES[0], "النص العربي يبقى كما هو")
    service.add_item(NAMES[2], "Straße, naïve, 日本語, 👩‍👩‍👧")
    tenant = await world.connect(service)
    await world.sync_ok(tenant)
    await world.check(tenant)
    service.add_item(NAMES[1], "متن فارسی با نیم‌فاصله می‌ماند")
    service.add_item(NAMES[3], "plain text")
    await world.sync_ok(tenant, full=service.arrives["new"] is Arrives.full)
    await world.check(tenant)


# A character number no program can hold, half of a character pair, and tags that never end.
HOSTILE = {
    "number": "before &#" + "9" * 5000 + "; after",
    "half": "before \ud83d after",
    "tags": "before " + "<a " * 400 + " after",
}


@pytest.mark.parametrize("kind", HOSTILE)
@pytest.mark.parametrize("key", ALL)
async def test_a_hostile_text_stops_nobody(world: World, key: str, kind: str) -> None:
    """The item itself may be left out; every other one arrives and later syncs go on."""
    service = SIMULATIONS[key]("alpha")
    title = f"Odd {HOSTILE[kind]}"[:60]
    try:
        odd = service.add_item(title, HOSTILE[kind])
    except UnicodeEncodeError:  # a file or a page is bytes; only its name can be odd
        service = SIMULATIONS[key]("alpha")
        try:
            odd = service.add_item(title, "plain")
        except UnicodeEncodeError:
            return  # its names are part of an address: this service cannot hold one either
    tenant = await world.connect(service)
    await world.sync_ok(tenant)
    service.new()
    await world.sync_ok(tenant, full=service.arrives["new"] is Arrives.full)
    held = await world.held(tenant)
    missing = {item for item, want in service.expected.items() if want.has_document} - set(held)
    assert missing <= {odd}


# -- slow services ----------------------------------------------------------------------------------


@pytest.mark.parametrize("key", ALL)
async def test_slow_service_is_waited_for(world: World, key: str) -> None:
    """Every answer takes 10 seconds: slow, but inside the time for one answer and for one page
    of up to 30 answers."""
    service = SIMULATIONS[key]("alpha")
    tenant = await world.connect(service)
    world.internet.delay = 10
    await world.sync_ok(tenant)
    await world.check(tenant)


@pytest.mark.parametrize("key", [expected_failure("never_ending_answer", key) for key in ALL])
async def test_answer_that_never_ends(world: World, key: str) -> None:
    """One byte every 20 seconds: each wait is short, all together would take days."""
    service = SIMULATIONS[key]("alpha")
    tenant = await world.connect(service)
    world.internet.faults = [Fault(fault_reply("drip"), on_list(service))]
    await world.sync(tenant)
    await recovers(world, tenant)
