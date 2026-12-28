"""Every account email: its event type, the facts it lists, and where its button leads.

The words are in ``locales/<language>.json`` under the same name. A template name is the name
here plus ``.html``, as in the delivery tasks and on the admin page.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from app.models.enums import EmailEventType as Event

SIGN_IN = "/login"
SECURITY = "/settings?tab=security"

Reason = Literal["account", "optional", "invitation"]


@dataclass(frozen=True)
class MessageSpec:
    event: Event
    # Where the button leads. None with ``token_link``: the link is made for one person, or
    # there is nothing to open (the reader has no account any more).
    path: str | None = None
    token_link: bool = False
    facts: tuple[str, ...] = ("time",)
    # The key in ``notes``: what to do if this was not expected.
    note: str = "unexpected"
    reason: Reason = "account"


MESSAGES: dict[str, MessageSpec] = {
    "invite": MessageSpec(
        Event.invite_received,
        token_link=True,
        facts=("organization", "role"),
        note="ignore",
        reason="invitation",
    ),
    "invitation_accepted": MessageSpec(
        Event.invitation_accepted,
        path="/admin/people/members",
        facts=("member", "role", "time"),
        note="none",
        reason="optional",
    ),
    "account_welcome": MessageSpec(
        Event.account_welcome,
        path=SIGN_IN,
        facts=("organization", "role"),
        note="none",
        reason="optional",
    ),
    "password_reset": MessageSpec(
        Event.password_reset, token_link=True, facts=(), note="ignore", reason="account"
    ),
    "verify_email": MessageSpec(
        Event.email_verification, token_link=True, facts=(), note="ignore", reason="account"
    ),
    "password_changed": MessageSpec(Event.password_changed, path=SIGN_IN, note="not_you"),
    "password_set_by_admin": MessageSpec(
        Event.password_changed, path=SIGN_IN, facts=("organization", "actor", "time")
    ),
    "role_changed": MessageSpec(
        Event.role_changed,
        path=SIGN_IN,
        facts=("organization", "old_role", "new_role", "actor", "time"),
    ),
    "account_deactivated": MessageSpec(
        Event.account_deactivated, facts=("organization", "actor", "time")
    ),
    "account_reactivated": MessageSpec(
        Event.account_reactivated, path=SIGN_IN, facts=("organization", "actor", "time")
    ),
    "member_removed": MessageSpec(Event.member_removed, facts=("organization", "actor", "time")),
    "account_deleted": MessageSpec(Event.account_deleted),
    "account_locked": MessageSpec(Event.account_locked, path="/forgot-password", note="locked"),
    "mfa_enabled": MessageSpec(Event.mfa_changed, path=SECURITY, note="not_you"),
    "mfa_disabled": MessageSpec(Event.mfa_changed, path=SECURITY, note="not_you"),
    "recovery_codes_regenerated": MessageSpec(Event.mfa_changed, path=SECURITY, note="not_you"),
    "mfa_reset": MessageSpec(
        Event.mfa_changed, path=SIGN_IN, facts=("organization", "actor", "time")
    ),
    "email_changed": MessageSpec(Event.email_changed, path=SIGN_IN),
    "email_changed_old": MessageSpec(Event.email_changed),
    "api_key_created": MessageSpec(
        Event.api_key_created,
        path="/admin/developers/api-keys",
        facts=("key_name", "organization", "time"),
        note="not_you",
    ),
    "service_token_created": MessageSpec(
        Event.api_key_created,
        path="/admin/developers/service-accounts",
        facts=("key_name", "organization", "time"),
        note="not_you",
    ),
}

ACCOUNT_TEMPLATES: tuple[str, ...] = tuple(f"{name}.html" for name in MESSAGES)

# Informational: people can turn these off. Every other account email is mandatory, because it
# tells about access or security, and its reader may no longer be able to open the settings.
OPTIONAL_EVENTS: frozenset[Event] = frozenset(
    spec.event for spec in MESSAGES.values() if spec.reason == "optional"
)
MANDATORY_EVENTS: frozenset[Event] = frozenset(
    spec.event for spec in MESSAGES.values() if spec.reason != "optional"
)


def message_name(template_name: str) -> str | None:
    """``role_changed`` for ``role_changed.html``; None when it is not an account email."""
    name = template_name.removesuffix(".html")
    return name if name in MESSAGES else None
