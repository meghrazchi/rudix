"""What the Microsoft Graph services have in common: sign-in, errors, and paging links."""

from __future__ import annotations

from typing import Any
from uuid import NAMESPACE_DNS, uuid5

from tests.connector_simulation.oauth import SignIn
from tests.connector_simulation.wire import Answer

GRAPH_DOCS = "https://learn.microsoft.com/en-us/graph"
GRAPH = "https://graph.microsoft.com"
ENTRA_DOCS = "https://learn.microsoft.com/en-us/entra/identity-platform/v2-oauth2-auth-code-flow"


def microsoft_sign_in(tenant: str, scopes: tuple[str, ...], **extra: str) -> SignIn:
    """The documentation: a new refresh token each time, granted scopes without offline_access."""
    base = f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0"
    granted = " ".join(scope for scope in scopes if scope != "offline_access")
    return SignIn(
        docs=(ENTRA_DOCS, f"{GRAPH_DOCS}/auth-v2-user"),
        authorize_url=f"{base}/authorize",
        token_url=f"{base}/token",
        scopes=scopes,
        authorize_extra=extra,
        refresh_extra=("scope",),
        rotates=True,
        expires_in=3599,
        # Microsoft has no address to give a token back.
        revoke=None,
        answer=lambda: {"scope": granted, "ext_expires_in": 3599},
    )


def stable_id(*names: object) -> str:
    """An id in Microsoft's form that is the same in every run and differs per customer."""
    return str(
        uuid5(
            NAMESPACE_DNS,
            "/".join(
                ascii(name)[1:-1] if isinstance(name, str) and not name.isascii() else str(name)
                for name in names
            ),
        )
    )


def graph_error(status: int, code: str, **headers: str) -> Answer:
    error: dict[str, Any] = {"code": code, "message": "simulated", "innerError": {"code": code}}
    return Answer(
        status,
        json={"error": error},
        headers={name.replace("_", "-"): value for name, value in headers.items()},
    )


def throttled(seconds: int) -> Answer:
    """``graph/throttling``: 429 with the seconds to wait."""
    return graph_error(429, "TooManyRequests", retry_after=str(seconds))
