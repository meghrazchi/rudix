"""Who can read a completed envelope. Pure functions; in doubt a person is left out.

A recipient counts only when DocuSign sent the envelope to their address and asked for nothing
else before showing it. Left out are, among others:

- embedded recipients: the sender's app vouches for them, DocuSign never used the address;
- recipients behind an access code, phone, or identity check, which Rudix cannot repeat;
- signing groups, in-person signers, and people who only manage or witness the signing;
- every recipient when document visibility is on or not reported: some documents may be hidden;
- every recipient of an envelope that somebody else sent: DocuSign does not document that it
  shows such conditions to anybody but the sender.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.domains.connectors.providers.docusign.account import Account
from app.domains.connectors.schemas.access import AccessPrincipal, ItemAccess

_READING_GROUPS = ("signers", "carbonCopies", "certifiedDeliveries")
# Any value in one of these means that the address alone does not open the envelope.
_EXTRA_CONDITIONS = (
    "clientUserId",
    "embeddedRecipientStartURL",
    "accessCode",
    "idCheckConfigurationName",
    "phoneAuthentication",
    "smsAuthentication",
    "signingGroupId",
    "excludedDocuments",
    "autoRespondedReason",
)


def is_true(value: object) -> bool:
    return str(value).lower() == "true"


def _is_false(value: object) -> bool:
    return str(value).lower() == "false"


def _person(user_id: object, email: object) -> AccessPrincipal | None:
    if not isinstance(email, str) or "@" not in email or len(email) > 320:
        return None
    if not isinstance(user_id, str) or not user_id.strip() or len(user_id) > 255:
        return None
    return AccessPrincipal.user(user_id.lower(), email)


def _reads(recipient: Mapping[str, Any]) -> bool:
    if str(recipient.get("status")).lower() != "completed":
        return False
    if str(recipient.get("deliveryMethod") or "email").lower() != "email":
        return False
    if any(recipient.get(name) for name in _EXTRA_CONDITIONS):
        return False
    if is_true(recipient.get("requireIdLookup")):
        return False
    identity = recipient.get("identityVerification")
    return not identity or (isinstance(identity, dict) and not identity.get("workflowId"))


def envelope_access(
    account: Account, envelope: Mapping[str, Any], recipients: Mapping[str, Any] | None
) -> ItemAccess:
    """The signed-in person, the sender, and the proven recipients.

    ``recipients`` is None when DocuSign refused to name them.
    """
    if recipients is None:
        return ItemAccess.unknown()
    given = envelope.get("sender")
    sender = given if isinstance(given, dict) else {}
    people = [
        _person(account.user_id, account.email),
        _person(sender.get("userId"), sender.get("email")),
    ]
    own = str(sender.get("userId")).lower() == account.user_id
    if own and _is_false(envelope.get("enforceSignerVisibility")):
        for group in _READING_GROUPS:
            people += [
                _person(entry.get("userId"), entry.get("email"))
                for entry in recipients.get(group) or []
                if isinstance(entry, dict) and _reads(entry)
            ]
    readers = [person for person in people if person is not None]
    return ItemAccess.restricted(readers) if readers else ItemAccess.unknown()
