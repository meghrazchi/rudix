"""One adapter call: the signed-in client, the settings, and who is connected."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

import httpx

from app.domains.connectors.providers.dropbox.client import DropboxClient
from app.domains.connectors.providers.dropbox.config import DropboxConfig
from app.domains.connectors.providers.dropbox.normalizer import require
from app.domains.connectors.schemas.access import AccessPrincipal, ItemAccess
from app.domains.connectors.services.provider_adapter import ConnectorAuthError


@dataclass
class Session:
    client: DropboxClient
    config: DropboxConfig
    # Who can read a file that is in no shared folder: the connected person.
    own_access: ItemAccess
    namespace: str | None
    # Names the connection for what is kept in memory.
    # Holds the token: keep it out of any representation.
    credential: dict[str, Any] = field(repr=False)


@asynccontextmanager
async def signed_in(
    credential: dict[str, Any], transport: httpx.AsyncBaseTransport | None, *, team: bool
) -> AsyncIterator[DropboxClient]:
    token = str(credential.get("access_token") or "")
    if not token:
        raise ConnectorAuthError("Dropbox is not connected")
    async with DropboxClient(token, transport) as client:
        if team:
            admin = await client.rpc("team/token/get_authenticated_admin", None, as_user=False)
            client.select_user = require(admin.get("admin_profile") or {}, "team_member_id")
        yield client


@asynccontextmanager
async def open_session(
    credential: dict[str, Any],
    config: DropboxConfig,
    transport: httpx.AsyncBaseTransport | None,
) -> AsyncIterator[Session]:
    async with signed_in(credential, transport, team=config.team_token) as client:
        me = await client.rpc("users/get_current_account", None)
        root = me.get("root_info") or {}
        if config.include_team_spaces and root.get(".tag") == "team":
            client.path_root = require(root, "root_namespace_id")
        email = me.get("email") if me.get("email_verified") is True else None
        person = AccessPrincipal.user(require(me, "account_id"), email)
        yield Session(client, config, ItemAccess.restricted([person]), client.path_root, credential)
