"""SAML response validation without the database (R09-10, 0.9.0).

Every case signs an IdP-shaped response with a key generated at test time
(``tests/saml_support.py``) and checks that the validator accepts exactly the valid ones.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from lxml import etree

from app.domains.sso.services import saml_signature
from app.domains.sso.services.saml_signature import (
    DIGEST_SHA1,
    DIGEST_SHA512,
    ECDSA_SHA256,
    ENVELOPED,
    EXC_C14N,
    RSA_SHA1,
    RSA_SHA512,
    SamlValidationError,
    certificate_count,
    load_certificates,
)
from app.domains.sso.services.saml_validation import (
    MAX_RESPONSE_BYTES,
    SamlValidationContext,
    parse_instant,
    validate_saml_response,
)
from tests.saml_support import (
    SAML_NS,
    SAMLP_NS,
    SamlParams,
    assertion_of,
    attributes_for,
    build_assertion,
    build_response,
    ec_keys,
    reparse,
    rsa_keys,
    sign_element,
    signed_response,
    to_bytes,
)

SP = "https://api.rudix.test/auth/sso/org-a/metadata"
ACS = "https://api.rudix.test/api/v1/auth/sso/org-a/callback"
IDP = "https://idp.example.test/entity"
EMAIL = "ada@corp.example"
NOW = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)


def _params(**overrides: Any) -> SamlParams:
    values: dict[str, Any] = {
        "sp_entity_id": SP,
        "acs_url": ACS,
        "idp_entity_id": IDP,
        "name_id": EMAIL,
        "attributes": attributes_for("okta", EMAIL),
        "in_response_to": "_req-1",
        "now": NOW,
    }
    values.update(overrides)
    return SamlParams(**values)


def _ctx(**overrides: Any) -> SamlValidationContext:
    values: dict[str, Any] = {
        "sp_entity_id": SP,
        "sp_acs_url": ACS,
        "idp_entity_id": IDP,
        "certificates": [rsa_keys().certificate],
        "require_signature": True,
        "allow_sha1": False,
        "clock_skew_seconds": 120,
        "now": NOW,
    }
    values.update(overrides)
    return SamlValidationContext(**values)


def _code(root: Any, ctx: SamlValidationContext | None = None) -> str:
    with pytest.raises(SamlValidationError) as excinfo:
        validate_saml_response(to_bytes(root), ctx or _ctx())
    return excinfo.value.code


# ── Valid responses ───────────────────────────────────────────────────────────


@pytest.mark.parametrize("flavor", ["okta", "entra", "google"])
@pytest.mark.parametrize("target", ["response", "assertion", "both"])
def test_signed_idp_shaped_responses_are_accepted(flavor: Any, target: Any) -> None:
    params = _params(attributes=attributes_for(flavor, EMAIL))
    root = signed_response(params, flavor=flavor, target=target)
    result = validate_saml_response(to_bytes(root), _ctx())
    assert result.name_id == EMAIL
    assert result.assertion_id == params.assertion_id
    assert result.in_response_to == "_req-1"
    assert result.issuer == IDP
    assert result.signed is True
    assert result.not_on_or_after == NOW + timedelta(minutes=5)
    assert result.attributes


def test_entra_claim_uris_and_seven_digit_timestamps_are_read() -> None:
    root = signed_response(
        _params(attributes=attributes_for("entra", EMAIL)), flavor="entra", target="assertion"
    )
    assert b".0000000Z" in to_bytes(root)
    result = validate_saml_response(to_bytes(root), _ctx())
    claim = "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/emailaddress"
    assert result.first_attribute(claim) == EMAIL
    assert result.first_attribute("missing") is None


def test_sha512_and_ecdsa_signatures_are_accepted() -> None:
    root = signed_response(
        _params(), signature_method=RSA_SHA512, digest_method=DIGEST_SHA512, target="assertion"
    )
    assert validate_saml_response(to_bytes(root), _ctx()).signed
    keys = ec_keys()
    root = signed_response(_params(), keys, signature_method=ECDSA_SHA256, target="assertion")
    assert validate_saml_response(to_bytes(root), _ctx(certificates=[keys.certificate])).signed


def test_any_configured_certificate_verifies_during_rotation() -> None:
    old, new = rsa_keys("Old IdP cert"), rsa_keys("New IdP cert")
    root = signed_response(_params(), new)
    ctx = _ctx(certificates=[old.certificate, new.certificate])
    assert validate_saml_response(to_bytes(root), ctx).signed


def test_whitespace_after_the_signature_is_kept_in_the_digest() -> None:
    root = reparse(build_response(_params()))
    sign_element(root, rsa_keys(), tail="\n    ")
    assert validate_saml_response(to_bytes(root), _ctx()).signed


def test_unsigned_response_is_accepted_only_when_signatures_are_not_required() -> None:
    root = build_response(_params())
    assert _code(root) == "saml_signature_missing"
    result = validate_saml_response(to_bytes(root), _ctx(require_signature=False))
    assert result.signed is False
    signed = signed_response(_params())
    assert validate_saml_response(to_bytes(signed), _ctx(require_signature=False, certificates=[]))


def test_comment_inside_name_id_cannot_truncate_the_value() -> None:
    root = reparse(build_response(_params(name_id="ada@corp.example")))
    name_id = assertion_of(root).find(f"{{{SAML_NS}}}Subject/{{{SAML_NS}}}NameID")
    comment = etree.Comment("x")
    comment.tail = ".attacker.example"
    name_id.append(comment)
    sign_element(root, rsa_keys())
    result = validate_saml_response(to_bytes(root), _ctx())
    assert result.name_id == "ada@corp.example.attacker.example"


# ── Signature failures ────────────────────────────────────────────────────────


def test_wrong_certificate_is_refused() -> None:
    root = signed_response(_params(), rsa_keys("Attacker"))
    assert _code(root) == "saml_signature_invalid"


def test_key_info_certificate_is_never_trusted() -> None:
    attacker = rsa_keys("Attacker with KeyInfo")
    root = signed_response(_params(), attacker, target="assertion")
    assert attacker.cert_b64.encode() in to_bytes(root)
    assert _code(root) == "saml_signature_invalid"


def test_ecdsa_signature_needs_an_ec_certificate() -> None:
    keys = ec_keys()
    root = signed_response(_params(), keys, signature_method=ECDSA_SHA256)
    assert _code(root) == "saml_signature_invalid"


def test_attribute_tampered_after_signing_is_refused() -> None:
    root = signed_response(_params(), target="assertion")
    value = assertion_of(root).find(f".//{{{SAML_NS}}}AttributeValue")
    value.text = "mallory@corp.example"
    assert _code(root) == "saml_digest_mismatch"


def test_tampered_signature_value_is_refused() -> None:
    root = signed_response(_params())
    value = root.find(".//{http://www.w3.org/2000/09/xmldsig#}SignatureValue")
    value.text = "AAAA" + value.text[4:]
    assert _code(root) == "saml_signature_invalid"


def test_signature_over_a_different_element_is_refused() -> None:
    root = reparse(build_response(_params()))
    status = root.find(f"{{{SAMLP_NS}}}Status")
    status.set("ID", "_status")
    sign_element(root, rsa_keys(), reference_uri="#_status")
    assert _code(root) == "saml_reference_invalid"


def test_empty_reference_uri_is_refused() -> None:
    root = reparse(build_response(_params()))
    sign_element(root, rsa_keys(), reference_uri="")
    assert _code(root) == "saml_reference_invalid"


def test_duplicate_ids_are_refused() -> None:
    params = _params()
    root = signed_response(params)
    extensions = etree.Element(f"{{{SAMLP_NS}}}Extensions")
    extensions.set("ID", params.assertion_id)
    root.insert(1, extensions)
    assert _code(root) == "saml_duplicate_id"


def test_second_unsigned_assertion_is_refused() -> None:
    root = signed_response(_params(), target="assertion")
    root.append(build_assertion(_params(name_id="mallory@corp.example")))
    assert _code(root) == "saml_assertion_count"


def test_signed_assertion_moved_out_of_the_response_is_refused() -> None:
    params = _params()
    root = signed_response(params, target="assertion")
    signed_assertion = assertion_of(root)
    extensions = etree.SubElement(root, f"{{{SAMLP_NS}}}Extensions")
    extensions.append(signed_assertion)
    assert _code(root) == "saml_assertion_count"


def test_two_signatures_on_one_element_are_refused() -> None:
    root = reparse(build_response(_params()))
    sign_element(root, rsa_keys())
    sign_element(root, rsa_keys())
    assert _code(root) == "saml_signature_invalid"


def test_sha1_is_refused_unless_allowed() -> None:
    root = signed_response(_params(), signature_method=RSA_SHA1, digest_method=DIGEST_SHA1)
    assert _code(root) == "saml_signature_algorithm"
    assert validate_saml_response(to_bytes(root), _ctx(allow_sha1=True)).signed


def test_sha1_digest_alone_is_refused() -> None:
    root = signed_response(_params(), digest_method=DIGEST_SHA1)
    assert _code(root) == "saml_signature_algorithm"


def test_inclusive_canonicalization_is_refused() -> None:
    root = reparse(build_response(_params()))
    sign_element(root, rsa_keys(), c14n_method="http://www.w3.org/2001/10/xml-c14n#")
    assert _code(root) == "saml_signature_algorithm"


@pytest.mark.parametrize(
    "transforms",
    [[EXC_C14N], [ENVELOPED], [ENVELOPED, EXC_C14N, EXC_C14N], [EXC_C14N, ENVELOPED]],
)
def test_only_enveloped_then_exclusive_c14n_transforms_are_accepted(
    transforms: list[str],
) -> None:
    root = reparse(build_response(_params()))
    sign_element(root, rsa_keys(), transforms=transforms)
    assert _code(root) == "saml_transform_invalid"


def test_missing_certificate_when_signed_and_required() -> None:
    root = signed_response(_params())
    assert _code(root, _ctx(certificates=[])) == "sso_certificate_missing"


def test_verify_rejects_a_signature_that_is_not_a_child() -> None:
    root = signed_response(_params())
    signature = saml_signature.direct_signature(root)
    with pytest.raises(SamlValidationError):
        saml_signature.verify_enveloped_signature(
            assertion_of(root), signature, certificates=[rsa_keys().certificate], allow_sha1=False
        )
    with pytest.raises(SamlValidationError) as excinfo:
        saml_signature.verify_enveloped_signature(
            root, signature, certificates=[], allow_sha1=False
        )
    assert excinfo.value.code == "sso_certificate_missing"


# ── Structure and status ──────────────────────────────────────────────────────


def test_encrypted_assertion_is_refused() -> None:
    root = reparse(build_response(_params()))
    root.remove(assertion_of(root))
    etree.SubElement(root, f"{{{SAML_NS}}}EncryptedAssertion")
    assert _code(root) == "saml_encrypted_unsupported"


def test_non_success_status_is_refused() -> None:
    root = signed_response(_params(status="urn:oasis:names:tc:SAML:2.0:status:Requester"))
    assert _code(root) == "saml_status_not_success"


def test_malformed_wrong_root_and_oversized_documents_are_refused() -> None:
    with pytest.raises(SamlValidationError) as excinfo:
        validate_saml_response(b"<not-closed>", _ctx())
    assert excinfo.value.code == "saml_malformed"
    with pytest.raises(SamlValidationError) as excinfo:
        validate_saml_response(to_bytes(build_assertion(_params())), _ctx())
    assert excinfo.value.code == "saml_not_a_response"
    with pytest.raises(SamlValidationError) as excinfo:
        validate_saml_response(b" " * (MAX_RESPONSE_BYTES + 1), _ctx())
    assert excinfo.value.code == "saml_too_large"


def test_missing_assertion_id_is_refused() -> None:
    root = reparse(build_response(_params()))
    del assertion_of(root).attrib["ID"]
    assert _code(root, _ctx(require_signature=False)) == "saml_malformed"


def test_bad_timestamp_is_refused() -> None:
    root = reparse(build_response(_params()))
    conditions = assertion_of(root).find(f"{{{SAML_NS}}}Conditions")
    conditions.set("NotOnOrAfter", "yesterday")
    sign_element(root, rsa_keys())
    assert _code(root) == "saml_malformed"
    assert parse_instant(None) is None
    assert parse_instant("2026-11-28T12:00:00") == NOW


# ── Conditions, audience, recipient, destination, issuer ─────────────────────


def test_expired_and_not_yet_valid_assertions_are_refused() -> None:
    expired = signed_response(
        _params(now=NOW - timedelta(minutes=10), confirmation_not_on_or_after=timedelta(hours=1))
    )
    assert _code(expired) == "saml_expired"
    future = signed_response(_params(not_before=timedelta(minutes=10)))
    assert _code(future) == "saml_not_yet_valid"
    confirmation_expired = signed_response(
        _params(confirmation_not_on_or_after=timedelta(minutes=-5))
    )
    assert _code(confirmation_expired) == "saml_expired"


def test_clock_skew_is_tolerated() -> None:
    root = signed_response(_params(not_before=timedelta(seconds=60)))
    assert validate_saml_response(to_bytes(root), _ctx(clock_skew_seconds=120))
    assert _code(root, _ctx(clock_skew_seconds=0)) == "saml_not_yet_valid"


def test_wrong_audience_recipient_destination_and_issuer_are_refused() -> None:
    assert _code(signed_response(_params(audience="https://other-sp"))) == "saml_audience_mismatch"
    assert (
        _code(signed_response(_params(recipient="https://other/acs"))) == "saml_recipient_mismatch"
    )
    assert (
        _code(signed_response(_params(destination="https://other/acs")))
        == "saml_destination_mismatch"
    )
    assert (
        _code(signed_response(_params(idp_entity_id="https://evil-idp"))) == "saml_issuer_mismatch"
    )
    assert (
        _code(signed_response(_params(response_issuer="https://evil-idp")))
        == "saml_issuer_mismatch"
    )


def test_destination_and_response_issuer_are_optional() -> None:
    root = signed_response(_params(destination=None, response_issuer=None))
    assert validate_saml_response(to_bytes(root), _ctx()).signed
    unconfigured_issuer = signed_response(_params(idp_entity_id="https://any-idp"))
    assert validate_saml_response(to_bytes(unconfigured_issuer), _ctx(idp_entity_id=None))


def test_missing_conditions_or_audience_restriction_is_refused() -> None:
    root = reparse(build_response(_params()))
    conditions = assertion_of(root).find(f"{{{SAML_NS}}}Conditions")
    for child in list(conditions):
        conditions.remove(child)
    sign_element(root, rsa_keys())
    assert _code(root) == "saml_audience_mismatch"
    root = reparse(build_response(_params()))
    assertion = assertion_of(root)
    assertion.remove(assertion.find(f"{{{SAML_NS}}}Conditions"))
    sign_element(root, rsa_keys())
    assert _code(root) == "saml_audience_mismatch"


def test_subject_without_bearer_confirmation_is_refused() -> None:
    root = reparse(build_response(_params()))
    confirmation = assertion_of(root).find(f".//{{{SAML_NS}}}SubjectConfirmation")
    confirmation.set("Method", "urn:oasis:names:tc:SAML:2.0:cm:holder-of-key")
    sign_element(root, rsa_keys())
    assert _code(root) == "saml_subject_confirmation_missing"


def test_confirmation_without_expiry_or_data_is_refused() -> None:
    root = reparse(build_response(_params()))
    data = assertion_of(root).find(f".//{{{SAML_NS}}}SubjectConfirmationData")
    del data.attrib["NotOnOrAfter"]
    sign_element(root, rsa_keys())
    assert _code(root) == "saml_subject_confirmation_missing"
    root = reparse(build_response(_params()))
    data = assertion_of(root).find(f".//{{{SAML_NS}}}SubjectConfirmationData")
    data.getparent().remove(data)
    sign_element(root, rsa_keys())
    assert _code(root) == "saml_subject_confirmation_missing"


def test_missing_name_id_or_subject_is_refused() -> None:
    root = reparse(build_response(_params()))
    name_id = assertion_of(root).find(f".//{{{SAML_NS}}}NameID")
    name_id.text = "  "
    sign_element(root, rsa_keys())
    assert _code(root) == "saml_name_id_missing"
    root = reparse(build_response(_params()))
    assertion = assertion_of(root)
    assertion.remove(assertion.find(f"{{{SAML_NS}}}Subject"))
    sign_element(root, rsa_keys())
    assert _code(root) == "saml_name_id_missing"


def test_in_response_to_must_agree_between_response_and_confirmation() -> None:
    root = reparse(build_response(_params()))
    root.set("InResponseTo", "_other-request")
    sign_element(root, rsa_keys())
    assert _code(root) == "saml_in_response_to_mismatch"


def test_idp_initiated_response_has_no_in_response_to() -> None:
    root = signed_response(_params(in_response_to=None))
    assert validate_saml_response(to_bytes(root), _ctx()).in_response_to is None


# ── Certificates ──────────────────────────────────────────────────────────────


def test_certificates_load_from_pem_and_base64_der() -> None:
    one, two = rsa_keys("Cert one"), rsa_keys("Cert two")
    assert len(load_certificates(one.cert_pem + "\n" + two.cert_pem)) == 2
    assert len(load_certificates(one.cert_b64)) == 1
    wrapped = "\n".join(one.cert_b64[i : i + 64] for i in range(0, len(one.cert_b64), 64))
    assert len(load_certificates(wrapped)) == 1
    assert len(load_certificates(one.cert_b64 + "\n\n" + two.cert_b64)) == 2
    assert load_certificates(None) == []
    assert load_certificates("  ") == []
    assert certificate_count(one.cert_pem) == 1
    assert certificate_count("not a certificate") is None
    with pytest.raises(SamlValidationError) as excinfo:
        load_certificates("-----BEGIN CERTIFICATE-----\nAAAA\n-----END CERTIFICATE-----")
    assert excinfo.value.code == "saml_certificate_invalid"
