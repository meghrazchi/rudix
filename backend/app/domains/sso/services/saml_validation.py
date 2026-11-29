"""SAML 2.0 response validation (R09-10, 0.9.0).

:func:`validate_saml_response` is pure: it parses the response with the hardened parser,
checks structure, signature, issuer, destination, time conditions, audience, and the bearer
subject confirmation, and returns the identity read only from the verified subtree that
signxml returned (1.0.0): the assertion's own signature, or the response signature whose
verified copy contains that assertion. A ``ds:Signature`` anywhere else is refused. The
stateful checks (``InResponseTo`` correlation and assertion replay) need the database and run
in :mod:`app.domains.sso.services.saml_state`.

Every refusal raises :class:`SamlValidationError` with a short code. The code goes to the
audit log; the HTTP answer is generic. Raw XML is never logged or returned.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from cryptography import x509

from app.domains.sso.services.saml_io import parse_untrusted_xml
from app.domains.sso.services.saml_signature import (
    SamlValidationError,
    direct_signature,
    ds,
    reject_duplicate_ids,
    verify_enveloped_signature,
)

SAML_NS = "urn:oasis:names:tc:SAML:2.0:assertion"
SAMLP_NS = "urn:oasis:names:tc:SAML:2.0:protocol"
STATUS_SUCCESS = "urn:oasis:names:tc:SAML:2.0:status:Success"
BEARER = "urn:oasis:names:tc:SAML:2.0:cm:bearer"
MAX_RESPONSE_BYTES = 256 * 1024


def saml(tag: str) -> str:
    return f"{{{SAML_NS}}}{tag}"


def samlp(tag: str) -> str:
    return f"{{{SAMLP_NS}}}{tag}"


@dataclass(frozen=True)
class SamlValidationContext:
    """What the organisation's configuration expects of a response."""

    sp_entity_id: str
    sp_acs_url: str
    idp_entity_id: str | None
    certificates: Sequence[x509.Certificate]
    require_signature: bool
    allow_sha1: bool
    clock_skew_seconds: int
    now: datetime


@dataclass(frozen=True)
class ValidatedAssertion:
    """Identity and correlation data read from the verified assertion."""

    name_id: str
    assertion_id: str
    issuer: str | None
    in_response_to: str | None
    not_on_or_after: datetime
    signed: bool
    attributes: dict[str, list[str]] = field(default_factory=dict)

    def first_attribute(self, name: str) -> str | None:
        values = self.attributes.get(name) or []
        return values[0] if values else None


def text_of(element: Any) -> str:
    """Full text of an element; ``itertext`` keeps text split by comments or children."""
    return "".join(element.itertext()).strip()


def parse_instant(value: str | None) -> datetime | None:
    """xs:dateTime to an aware UTC datetime; naive values are read as UTC."""
    if value is None:
        return None
    try:
        parsed = datetime.fromisoformat(value.strip())
    except ValueError as exc:
        raise SamlValidationError("saml_malformed") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _parse(xml_bytes: bytes) -> Any:
    if len(xml_bytes) > MAX_RESPONSE_BYTES:
        raise SamlValidationError("saml_too_large")
    try:
        root = parse_untrusted_xml(xml_bytes)
    except ValueError as exc:
        raise SamlValidationError("saml_malformed") from exc
    if root.tag != samlp("Response"):
        raise SamlValidationError("saml_not_a_response")
    return root


def _single_assertion(root: Any) -> Any:
    if next(root.iter(saml("EncryptedAssertion")), None) is not None:
        raise SamlValidationError("saml_encrypted_unsupported")
    assertions = list(root.iter(saml("Assertion")))
    if len(assertions) != 1 or assertions[0].getparent() is not root:
        raise SamlValidationError("saml_assertion_count")
    return assertions[0]


def _check_status(root: Any) -> None:
    status_code = root.find(f"{samlp('Status')}/{samlp('StatusCode')}")
    if status_code is None or status_code.get("Value") != STATUS_SUCCESS:
        raise SamlValidationError("saml_status_not_success")


@dataclass(frozen=True)
class _VerifiedView:
    """Where later checks read from: verified copies when signed, the parsed document if not."""

    signed: bool
    response: Any
    assertion: Any


def _reject_stray_signatures(root: Any, allowed: Sequence[Any]) -> None:
    """Refuse a ``ds:Signature`` anywhere but directly under the Response or the Assertion."""
    for signature in root.iter(ds("Signature")):
        if not any(signature is candidate for candidate in allowed):
            raise SamlValidationError("saml_signature_unexpected")


def _covered_assertion(verified_response: Any, assertion: Any) -> Any:
    """The assertion inside the verified response subtree; it must be the one in use."""
    covered = verified_response.findall(saml("Assertion"))
    if len(covered) != 1 or covered[0].get("ID") != assertion.get("ID"):
        raise SamlValidationError("saml_assertion_not_signed")
    return covered[0]


def _verify_signatures(root: Any, assertion: Any, ctx: SamlValidationContext) -> _VerifiedView:
    """Verify every signature present; return the verified views to read from.

    When signed, the assertion used is the one covered by a verified signature: its own, or
    the response signature whose verified subtree contains it. Nothing later reads identity,
    conditions or attributes from the original document.
    """
    response_signature = direct_signature(root)
    assertion_signature = direct_signature(assertion)
    present = [s for s in (response_signature, assertion_signature) if s is not None]
    _reject_stray_signatures(root, present)
    unsigned = _VerifiedView(signed=False, response=root, assertion=assertion)
    if not present:
        if ctx.require_signature:
            raise SamlValidationError("saml_signature_missing")
        return unsigned
    if not ctx.certificates:
        if ctx.require_signature:
            raise SamlValidationError("sso_certificate_missing")
        return unsigned
    response_view, assertion_view = root, None
    if response_signature is not None:
        response_view = verify_enveloped_signature(
            root, response_signature, certificates=ctx.certificates, allow_sha1=ctx.allow_sha1
        )
        assertion_view = _covered_assertion(response_view, assertion)
    if assertion_signature is not None:
        assertion_view = verify_enveloped_signature(
            assertion, assertion_signature, certificates=ctx.certificates, allow_sha1=ctx.allow_sha1
        )
    return _VerifiedView(signed=True, response=response_view, assertion=assertion_view)


def _check_issuer(root: Any, assertion: Any, ctx: SamlValidationContext) -> str | None:
    assertion_issuer_el = assertion.find(saml("Issuer"))
    assertion_issuer = text_of(assertion_issuer_el) if assertion_issuer_el is not None else None
    response_issuer_el = root.find(saml("Issuer"))
    if ctx.idp_entity_id:
        if assertion_issuer != ctx.idp_entity_id:
            raise SamlValidationError("saml_issuer_mismatch")
        if response_issuer_el is not None and text_of(response_issuer_el) != ctx.idp_entity_id:
            raise SamlValidationError("saml_issuer_mismatch")
    return assertion_issuer


def _check_destination(root: Any, ctx: SamlValidationContext) -> None:
    destination = root.get("Destination")
    if destination is not None and destination != ctx.sp_acs_url:
        raise SamlValidationError("saml_destination_mismatch")


def _check_window(
    not_before: datetime | None, not_on_or_after: datetime | None, ctx: SamlValidationContext
) -> None:
    skew = timedelta(seconds=ctx.clock_skew_seconds)
    if not_before is not None and ctx.now + skew < not_before:
        raise SamlValidationError("saml_not_yet_valid")
    if not_on_or_after is not None and ctx.now - skew >= not_on_or_after:
        raise SamlValidationError("saml_expired")


def _check_conditions(assertion: Any, ctx: SamlValidationContext) -> datetime | None:
    conditions = assertion.find(saml("Conditions"))
    if conditions is None:
        raise SamlValidationError("saml_audience_mismatch")
    not_on_or_after = parse_instant(conditions.get("NotOnOrAfter"))
    _check_window(parse_instant(conditions.get("NotBefore")), not_on_or_after, ctx)
    restrictions = conditions.findall(saml("AudienceRestriction"))
    if not restrictions:
        raise SamlValidationError("saml_audience_mismatch")
    for restriction in restrictions:
        audiences = {text_of(a) for a in restriction.findall(saml("Audience"))}
        if ctx.sp_entity_id not in audiences:
            raise SamlValidationError("saml_audience_mismatch")
    return not_on_or_after


def _check_subject(
    assertion: Any, response_in_response_to: str | None, ctx: SamlValidationContext
) -> tuple[str, datetime, str | None]:
    subject = assertion.find(saml("Subject"))
    if subject is None:
        raise SamlValidationError("saml_name_id_missing")
    name_id_el = subject.find(saml("NameID"))
    name_id = text_of(name_id_el) if name_id_el is not None else ""
    if not name_id:
        raise SamlValidationError("saml_name_id_missing")
    reason = "saml_subject_confirmation_missing"
    for confirmation in subject.findall(saml("SubjectConfirmation")):
        if confirmation.get("Method") != BEARER:
            continue
        data = confirmation.find(saml("SubjectConfirmationData"))
        if data is None:
            continue
        if data.get("Recipient") != ctx.sp_acs_url:
            reason = "saml_recipient_mismatch"
            continue
        expires = parse_instant(data.get("NotOnOrAfter"))
        if expires is None:
            continue
        _check_window(parse_instant(data.get("NotBefore")), expires, ctx)
        confirmation_irt = data.get("InResponseTo")
        if (
            confirmation_irt is not None
            and response_in_response_to is not None
            and confirmation_irt != response_in_response_to
        ):
            raise SamlValidationError("saml_in_response_to_mismatch")
        # The confirmation sits inside the assertion (signed even when only the assertion
        # is), so its value is preferred over the Response attribute.
        return name_id, expires, confirmation_irt or response_in_response_to
    raise SamlValidationError(reason)


def _attributes(assertion: Any) -> dict[str, list[str]]:
    attributes: dict[str, list[str]] = {}
    for statement in assertion.findall(saml("AttributeStatement")):
        for attribute in statement.findall(saml("Attribute")):
            name = attribute.get("Name")
            if not name:
                continue
            values = [text_of(v) for v in attribute.findall(saml("AttributeValue"))]
            attributes.setdefault(name, []).extend(v for v in values if v)
    return attributes


def validate_saml_response(xml_bytes: bytes, ctx: SamlValidationContext) -> ValidatedAssertion:
    """Validate a decoded ``SAMLResponse`` document; raise :class:`SamlValidationError`."""
    root = _parse(xml_bytes)
    assertion = _single_assertion(root)
    reject_duplicate_ids(root)
    _check_status(root)
    view = _verify_signatures(root, assertion, ctx)
    response, assertion = view.response, view.assertion
    issuer = _check_issuer(response, assertion, ctx)
    _check_destination(response, ctx)
    conditions_expiry = _check_conditions(assertion, ctx)
    name_id, confirmation_expiry, in_response_to = _check_subject(
        assertion, response.get("InResponseTo"), ctx
    )
    assertion_id = assertion.get("ID")
    if not assertion_id:
        raise SamlValidationError("saml_malformed")
    expiry = min(e for e in (conditions_expiry, confirmation_expiry) if e is not None)
    return ValidatedAssertion(
        name_id=name_id,
        assertion_id=assertion_id,
        issuer=issuer,
        in_response_to=in_response_to,
        not_on_or_after=expiry,
        signed=view.signed,
        attributes=_attributes(assertion),
    )


__all__ = [
    "BEARER",
    "MAX_RESPONSE_BYTES",
    "SAMLP_NS",
    "SAML_NS",
    "STATUS_SUCCESS",
    "SamlValidationContext",
    "SamlValidationError",
    "ValidatedAssertion",
    "parse_instant",
    "text_of",
    "validate_saml_response",
]
