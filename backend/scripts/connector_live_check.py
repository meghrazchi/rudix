#!/usr/bin/env python3
"""Try one connector against the real service, reading a few items only.

Off by default and never part of the tests: it needs an access token or key of an account you
made for this purpose (see docs/connectors/LIVE_CHECK.md). Nothing is stored in Rudix, nothing is changed
at the service, and the output holds step names, counts, and error codes only: no token, name,
or text.

The token or key comes from the environment or from a file outside the repository:
    CONNECTOR_LIVE_TOKEN     access token
    CONNECTOR_LIVE_KEY       JSON object with the sign-in fields, for a source without OAuth
    CONNECTOR_LIVE_SETTINGS  JSON object with the settings of the connection (may be left out)
    --credentials FILE       JSON file: {"access_token": "...", "settings": {...}},
                             or "key": {...} instead of the token

Usage:
    PYTHONPATH=. python scripts/connector_live_check.py --provider github [--items 3]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, TextIO
from uuid import uuid4

import httpx
import structlog
from pydantic import SecretStr

import app.domains.connectors.providers  # noqa: F401 - registers the adapters
from app.domains.connectors.schemas.connectors import ProviderRegistration
from app.domains.connectors.services.deadline import with_deadline
from app.domains.connectors.services.key_sign_in import KeySignInError, key_payload
from app.domains.connectors.services.provider_adapter import ConnectorContentError
from app.domains.connectors.services.provider_registry import default_provider_registry
from app.domains.connectors.services.setup_schema import missing_settings
from app.domains.connectors.services.sync.common import FILE_ITEM_TYPES
from app.domains.connectors.services.sync.errors import describe
from app.domains.connectors.services.sync_engine import default_sync_adapter_registry

REPOSITORY = Path(__file__).resolve().parents[2]
MAX_ITEMS = 10
_MAX_PAGES = 20
_STEP_SECONDS = 120.0


class UsageError(Exception):
    """The command cannot start; the message holds no secret."""


class _Failed(Exception):
    """A step failed with this error code."""


def read_credential(
    path: str | None, environ: Mapping[str, str], registration: ProviderRegistration
) -> dict[str, Any]:
    if path is not None:
        file = Path(path).expanduser().resolve()
        if file.is_relative_to(REPOSITORY):
            raise UsageError("keep the credentials file outside the repository")
        try:
            data = json.loads(file.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise UsageError("the credentials file is missing or is no JSON") from exc
    else:
        data = {
            "access_token": environ.get("CONNECTOR_LIVE_TOKEN"),
            "key": _from_json(environ, "CONNECTOR_LIVE_KEY"),
            "settings": _from_json(environ, "CONNECTOR_LIVE_SETTINGS"),
        }
    settings = data.get("settings") or {} if isinstance(data, dict) else None
    if not isinstance(settings, dict):
        raise UsageError("settings must be a JSON object")
    credential = {**settings, **_sign_in(data, registration)}
    if missing := missing_settings(registration, credential):
        raise UsageError(f"these settings are needed: {', '.join(missing)}")
    return {**credential, "connection_scope": f"live-check:{uuid4()}"}


def _from_json(environ: Mapping[str, str], name: str) -> Any:
    try:
        return json.loads(environ.get(name) or "{}")
    except ValueError as exc:
        raise UsageError(f"{name} is no JSON") from exc


def _sign_in(data: dict[str, Any], registration: ProviderRegistration) -> dict[str, Any]:
    if registration.sign_in is None:
        if not data.get("access_token"):
            raise UsageError("an access token is needed")
        return {"access_token": str(data["access_token"])}
    key = data.get("key")
    if not isinstance(key, dict) or not key:
        raise UsageError("a key is needed: a JSON object with the sign-in fields")
    try:
        fields = {name: SecretStr(str(value)) for name, value in key.items()}
        return key_payload(registration, fields).model_dump()
    except KeySignInError as exc:
        raise UsageError(str(exc)) from exc


async def _step[T](call: Any) -> T:
    try:
        return await with_deadline(call, _STEP_SECONDS)  # type: ignore[no-any-return]
    except Exception as exc:
        # The code only: messages of a service can hold names or addresses.
        raise _Failed(describe(exc)[0]) from exc


async def _site(registration: ProviderRegistration, credential: dict[str, Any]) -> dict[str, Any]:
    """Atlassian: the first site of the account, as after a sign-in."""
    endpoint = registration.oauth.accessible_resources_endpoint if registration.oauth else None
    if endpoint is None or credential.get("cloud_id"):
        return {}
    async with httpx.AsyncClient(timeout=30) as client:
        response = await client.get(
            endpoint,
            headers={
                "Authorization": f"Bearer {credential['access_token']}",
                "Accept": "application/json",
            },
        )
    response.raise_for_status()
    sites = response.json()
    if not sites:
        return {}
    return {
        "cloud_id": sites[0].get("id"),
        "site_url": sites[0].get("url"),
        "accessible_resources": sites,
    }


async def _list(adapter: Any, credential: dict[str, Any], wanted: int) -> list[Any]:
    found: list[Any] = []
    cursor: dict[str, Any] = {}
    ids = {"organization_id": str(uuid4()), "connection_id": str(uuid4())}
    for _ in range(_MAX_PAGES):
        page = await adapter.list_items(
            **ids,
            external_source_id=None,
            provider_source_id=None,
            decrypted_credential=credential,
            cursor=cursor,
            page_size=wanted,
        )
        found += page.items
        readable = any(item.item_type in FILE_ITEM_TYPES for item in found)
        if not page.next_cursor or (len(found) >= wanted and readable):
            break
        cursor = json.loads(json.dumps(page.next_cursor))
    return found


async def check(
    registration: ProviderRegistration, credential: dict[str, Any], wanted: int, out: TextIO
) -> bool:
    """Runs the steps and prints one line for each; False when one failed."""
    adapter = default_sync_adapter_registry.require(registration.key)
    step = "account"
    try:
        credential = {**credential, **await _step(_site(registration, credential))}
        step = "list"
        items: list[Any] = await _step(_list(adapter, credential, wanted))
        print(f"list: ok, {len(items)} items", file=out)
        step = "read"
        files = [item for item in items if item.item_type in FILE_ITEM_TYPES][:wanted]
        read = 0
        for item in files:
            try:
                content: Any = await _step(
                    adapter.download_file_content(
                        provider_item_id=item.provider_item_id,
                        mime_type=item.mime_type,
                        decrypted_credential=credential,
                    )
                )
            except _Failed as failed:
                if not isinstance(failed.__cause__, ConnectorContentError):
                    raise
                content = None
            read += content is not None
        print(f"read: ok, {read} of {len(files)} items have text or a file", file=out)
    except _Failed as failed:
        print(f"{step}: failed ({failed})", file=out)
        return False
    return True


def main(
    argv: Sequence[str] | None = None,
    *,
    environ: Mapping[str, str] = os.environ,
    out: TextIO = sys.stdout,
) -> int:
    parser = argparse.ArgumentParser(description="Try one connector against the real service.")
    keys = sorted(registration.key for registration in default_provider_registry.list())
    parser.add_argument("--provider", required=True, choices=keys)
    parser.add_argument("--credentials", metavar="FILE", help="JSON file outside the repository")
    parser.add_argument("--items", type=int, default=3, choices=range(1, MAX_ITEMS + 1))
    args = parser.parse_args(argv)
    registration = default_provider_registry.require(args.provider)
    try:
        if environ.get("CI"):
            raise UsageError("this check is for a person at a terminal, not for CI")
        credential = read_credential(args.credentials, environ, registration)
    except UsageError as exc:
        print(f"not started: {exc}", file=out)
        return 2
    structlog.configure(wrapper_class=structlog.make_filtering_bound_logger(logging.CRITICAL))
    logging.disable(logging.CRITICAL)
    return 0 if asyncio.run(check(registration, credential, args.items, out)) else 1


if __name__ == "__main__":
    sys.exit(main())
