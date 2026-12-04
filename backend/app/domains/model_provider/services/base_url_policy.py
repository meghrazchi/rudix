"""Where an organization key may be sent (1.1.0, R11-09).

A key's ``base_url`` is optional: without one the provider's default host is used. With one,
it must use ``https``, carry no user info or private port, name a host on
``MODEL_PROVIDER_ALLOWED_HOSTS`` (exact match), and resolve only to public addresses (the
F166/C1 egress guard refuses private, loopback, link-local, and metadata targets). The DNS
check runs when the key is set and verified; the allowlist is checked again whenever a client
is built, so removing a host from the list stops its keys.
"""

from __future__ import annotations

from urllib.parse import urlsplit

from app.core.config import settings
from app.core.egress_guard import (
    EgressBlockedError,
    EgressTarget,
    check_url_syntax,
    resolve_checked_target,
)
from app.core.settings.model_credentials import allowed_host_set

_TARGET: EgressTarget = "model_provider"


class BaseUrlNotAllowedError(ValueError):
    """The base URL is not an allowed target; ``code`` is safe to return."""

    code = "base_url_not_allowed"

    def __init__(self) -> None:
        super().__init__(self.code)


def _host(url: str) -> str:
    return (urlsplit(url).hostname or "").strip().rstrip(".").lower()


def check_base_url_syntax(url: str) -> str:
    """The URL without a trailing slash when syntax and allowlist accept it (no DNS)."""
    try:
        check_url_syntax(url, target=_TARGET, require_https=True)
    except EgressBlockedError:
        raise BaseUrlNotAllowedError() from None
    if _host(url) not in allowed_host_set(settings.model_provider_allowed_hosts):
        raise BaseUrlNotAllowedError()
    return url.rstrip("/")


async def check_base_url(url: str) -> str:
    """``check_base_url_syntax`` plus resolution: every address must be public."""
    checked = check_base_url_syntax(url)
    try:
        await resolve_checked_target(checked, target=_TARGET, require_https=True)
    except EgressBlockedError:
        raise BaseUrlNotAllowedError() from None
    return checked


def base_url_allowed(url: str) -> bool:
    """Whether a stored base URL may still be used (syntax and allowlist, no DNS)."""
    try:
        check_base_url_syntax(url)
    except BaseUrlNotAllowedError:
        return False
    return True
