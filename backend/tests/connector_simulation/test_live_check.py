"""``scripts/connector_live_check.py`` itself, against the simulated services."""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import pytest

from app.domains.connectors.services.provider_registry import default_provider_registry
from scripts import connector_live_check as live
from tests.connector_simulation.registry import SIMULATIONS
from tests.connector_simulation.service import Service
from tests.connector_simulation.world import World

pytestmark = pytest.mark.timeout(60)
GITHUB = default_provider_registry.require("github")
TOKEN = "placeholder"


async def check(world: World, service: Service) -> tuple[bool, str]:
    await world.connect(service)
    out = io.StringIO()
    registration = default_provider_registry.require(service.key)
    settings = {**service.connect, **service.settings}
    if registration.sign_in is not None:
        environ = {"CONNECTOR_LIVE_KEY": json.dumps(service.key_fields())}
    else:
        environ = {"CONNECTOR_LIVE_TOKEN": service.auth.access}
        settings |= service.auth.spec.keeps
    environ["CONNECTOR_LIVE_SETTINGS"] = json.dumps(settings)
    credential = live.read_credential(None, environ, registration)
    passed = await live.check(registration, credential, 3, out)
    said = out.getvalue()
    assert service.name not in said
    assert not any(secret in said for secret in service.secrets())
    return passed, said


@pytest.mark.parametrize("key", sorted(SIMULATIONS))
async def test_live_check_reads_a_few_items(world: World, key: str) -> None:
    passed, said = await check(world, SIMULATIONS[key]("alpha"))
    assert passed, said
    assert "list: ok" in said and "read: ok" in said and "read: ok, 0" not in said


async def test_live_check_says_what_failed(world: World) -> None:
    service = SIMULATIONS["box"]("alpha")
    original = service.answer
    service.answer = lambda call: (  # type: ignore[method-assign]
        original(call) if service.auth.is_token_call(call) else service.unauthorized()
    )
    assert await check(world, service) == (False, "list: failed (auth_error)\n")


@pytest.mark.parametrize(
    ("environ", "said"),
    [
        ({"CI": "true", "CONNECTOR_LIVE_TOKEN": TOKEN}, "not for CI"),
        ({}, "an access token is needed"),
        ({"CONNECTOR_LIVE_TOKEN": TOKEN, "CONNECTOR_LIVE_SETTINGS": "{"}, "is no JSON"),
        ({"CONNECTOR_LIVE_TOKEN": TOKEN, "CONNECTOR_LIVE_SETTINGS": "[1]"}, "must be a JSON"),
        ({"CONNECTOR_LIVE_TOKEN": TOKEN}, "these settings are needed: repositories"),
    ],
)
def test_live_check_does_not_start(environ: dict[str, str], said: str) -> None:
    out = io.StringIO()
    assert live.main(["--provider", "github"], environ=environ, out=out) == 2
    assert said in out.getvalue() and TOKEN not in out.getvalue()


@pytest.mark.parametrize(
    ("environ", "said"),
    [
        ({"CONNECTOR_LIVE_TOKEN": TOKEN}, "a key is needed"),
        ({"CONNECTOR_LIVE_KEY": "{"}, "CONNECTOR_LIVE_KEY is no JSON"),
        ({"CONNECTOR_LIVE_KEY": '["placeholder"]'}, "a key is needed"),
        ({"CONNECTOR_LIVE_KEY": '{"secret_access_key": "placeholder"}'}, "Access key ID: a value"),
    ],
)
def test_live_check_with_a_key_does_not_start(environ: dict[str, str], said: str) -> None:
    out = io.StringIO()
    assert live.main(["--provider", "amazon_s3"], environ=environ, out=out) == 2
    assert said in out.getvalue() and TOKEN not in out.getvalue()


def test_credentials_file(tmp_path: Path) -> None:
    file = tmp_path / "live.json"
    settings: dict[str, Any] = {"repositories": ["octo/hello"]}
    file.write_text(json.dumps({"access_token": TOKEN, "settings": settings}))
    credential = live.read_credential(str(file), {}, GITHUB)
    assert credential["access_token"] == TOKEN
    assert credential["repositories"] == ["octo/hello"]
    with pytest.raises(live.UsageError, match="outside the repository"):
        live.read_credential(__file__, {}, GITHUB)
    with pytest.raises(live.UsageError, match="missing or is no JSON"):
        live.read_credential(str(tmp_path / "none.json"), {}, GITHUB)
