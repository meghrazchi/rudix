"""Which DocuSign account is read, and the documented calls to its envelopes."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from app.domains.connectors.providers.docusign.client import DocuSignClient, checked_api_base
from app.domains.connectors.providers.docusign.registration import GUID_PATTERN
from app.domains.connectors.services.provider_adapter import (
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
)

INCLUDE = "documents,folders"


@dataclass(frozen=True)
class Account:
    account_id: str
    api_base: str
    # The signed-in person, who can open every envelope the API lists.
    user_id: str
    email: str | None

    @property
    def envelopes_url(self) -> str:
        return f"{self.api_base}/restapi/v2.1/accounts/{self.account_id}/envelopes"


@dataclass(frozen=True)
class EnvelopePage:
    envelopes: list[dict[str, Any]]
    # Position of the next page, None on the last one.
    following: int | None


def choose_account(user_info: Mapping[str, Any], wanted: str) -> Account:
    """The account named in the settings, else the default one."""
    listed = user_info.get("accounts")
    if not isinstance(listed, list):
        raise ConnectorProviderUnavailableError("DocuSign named no accounts")
    accounts = [entry for entry in listed if isinstance(entry, dict)]
    if wanted:
        found = [a for a in accounts if str(a.get("account_id")).lower() == wanted]
        problem = "The signed-in person cannot use the DocuSign account in the settings."
    else:
        found = [a for a in accounts if a.get("is_default") in (True, "true")]
        problem = "DocuSign names no default account. Enter the account ID in the settings."
    if len(found) != 1:
        raise ConnectorPermissionError(problem)
    account_id = str(found[0].get("account_id")).lower()
    if re.fullmatch(GUID_PATTERN, account_id) is None:
        raise ConnectorProviderUnavailableError("DocuSign named an account without a valid ID")
    user_id = str(user_info.get("sub") or "").lower()
    if re.fullmatch(GUID_PATTERN, user_id) is None:
        raise ConnectorProviderUnavailableError("DocuSign did not say who signed in")
    email = user_info.get("email")
    return Account(
        account_id=account_id,
        api_base=checked_api_base(found[0].get("base_uri")),
        user_id=user_id,
        email=email if isinstance(email, str) else None,
    )


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _envelopes(data: Mapping[str, Any], *, required: bool) -> list[dict[str, Any]]:
    rows = data.get("envelopes")
    if rows is None and not required:
        return []
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ConnectorProviderUnavailableError("DocuSign page has no list of envelopes")
    return rows


async def _list(
    client: DocuSignClient, account: Account, params: dict[str, str | int], *, start: int
) -> EnvelopePage:
    data = await client.get_json(account.envelopes_url, {**params, "start_position": start})
    total = str(data.get("totalSetSize", ""))
    if not total.isdecimal():
        raise ConnectorProviderUnavailableError("DocuSign page does not say how many there are")
    # A search without a match has no list at all.
    rows = _envelopes(data, required=int(total) > start)
    following = start + len(rows)
    if data.get("nextUri"):
        if not rows:
            raise ConnectorProviderUnavailableError("DocuSign page is empty but not the last one")
        return EnvelopePage(rows, following)
    if following < int(total):
        raise ConnectorProviderUnavailableError("DocuSign ended the list too early")
    return EnvelopePage(rows, None)


async def list_completed(
    client: DocuSignClient,
    account: Account,
    *,
    oldest: datetime,
    start: int,
    count: int,
) -> EnvelopePage:
    """Envelopes completed since a time, oldest first: new ones never shift the positions."""
    return await _list(
        client,
        account,
        {
            "from_date": _iso(oldest),
            "from_to_status": "Completed",
            "status": "completed",
            "include": INCLUDE,
            "order_by": "completed",
            "order": "asc",
            "count": count,
        },
        start=start,
    )


async def list_changed(
    client: DocuSignClient,
    account: Account,
    *,
    since: datetime,
    start: int,
    count: int,
) -> EnvelopePage:
    """Envelopes completed or deleted since a time, oldest change first."""
    return await _list(
        client,
        account,
        {
            "from_date": _iso(since),
            "from_to_status": "Changed",
            "status": "completed,deleted",
            "include": INCLUDE,
            "order_by": "status_changed",
            "order": "asc",
            "count": count,
        },
        start=start,
    )


async def envelopes_by_id(
    client: DocuSignClient, account: Account, envelope_ids: Sequence[str]
) -> list[dict[str, Any]]:
    """Several envelopes with one call, which does not count as polling a single envelope."""
    data = await client.get_json(
        account.envelopes_url,
        {
            "envelope_ids": ",".join(envelope_ids),
            "include": INCLUDE,
            "count": len(envelope_ids),
        },
    )
    return _envelopes(data, required=False)


async def one_envelope(
    client: DocuSignClient, account: Account, envelope_id: str
) -> dict[str, Any]:
    return await client.get_json(f"{account.envelopes_url}/{envelope_id}", {"include": INCLUDE})


async def recipients_of(
    client: DocuSignClient, account: Account, envelope_id: str
) -> dict[str, Any]:
    """The list of envelopes leaves out ``clientUserId``, which access depends on."""
    return await client.get_json(f"{account.envelopes_url}/{envelope_id}/recipients")


async def download_document(
    client: DocuSignClient, account: Account, envelope_id: str, document_id: str
) -> bytes | None:
    return await client.get_pdf(f"{account.envelopes_url}/{envelope_id}/documents/{document_id}")
