"""SAML signature wrapping and related attacks against the signxml verifier (R10-04, 1.0.0).

Every vector starts from a correctly signed IdP-shaped response (``tests/saml_support.py``)
and is refused with a specific code. Over HTTP the answer is always the generic
``invalid_saml_response``; the specific reason is only in the audit log.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import pytest
from httpx import AsyncClient
from lxml import etree
from signxml import VerifyResult, XMLVerifier
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.sso.services import saml_signature, saml_validation
from app.domains.sso.services.saml_io import hardened_xml_parser
from app.domains.sso.services.saml_signature import (
    DIGEST_SHA1,
    DS_NS,
    RSA_SHA1,
    SamlValidationError,
    signature_location,
    verification_time,
)
from app.domains.sso.services.saml_validation import (
    SamlValidationContext,
    validate_saml_response,
)
from tests.saml_support import (
    ENTITY_EXPANSION,
    EXTERNAL_ENTITY,
    SAML_NS,
    SAMLP_NS,
    SamlParams,
    assertion_of,
    build_response,
    comment_in_name_id,
    duplicate_response_id,
    expired_rsa_keys,
    move_signed_assertion,
    params_for_config,
    reparse,
    rsa_keys,
    sign_element,
    signed_response,
    stray_signature,
    to_b64,
    to_bytes,
    wrap_unsigned_assertion,
)
from tests.test_sso_callback_security import (  # noqa: F401 - the fixture is used by name
    _assert_rejected,
    _post,
    _setup,
    client,
)

SP = "https://api.rudix.test/auth/sso/org-w/metadata"
ACS = "https://api.rudix.test/api/v1/auth/sso/org-w/callback"
IDP = "https://idp.example.test/entity"
EMAIL = "ada@corp.example"
NOW = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
EXC_C14N_WITH_COMMENTS = "http://www.w3.org/2001/10/xml-exc-c14n#WithComments"
C14N_11 = "http://www.w3.org/2006/12/xml-c14n11"


def _params(**overrides: Any) -> SamlParams:
    values: dict[str, Any] = {
        "sp_entity_id": SP,
        "acs_url": ACS,
        "idp_entity_id": IDP,
        "name_id": EMAIL,
        "attributes": {"email": [EMAIL]},
        "in_response_to": "_req-w",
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


def _code(root_or_bytes: Any, ctx: SamlValidationContext | None = None) -> str:
    data = root_or_bytes if isinstance(root_or_bytes, bytes) else to_bytes(root_or_bytes)
    with pytest.raises(SamlValidationError) as excinfo:
        validate_saml_response(data, ctx or _ctx())
    return excinfo.value.code


def _signed_with(**sign_kwargs: Any) -> Any:
    root = reparse(build_response(_params()))
    sign_element(root, rsa_keys(), **sign_kwargs)
    return root


# ── Vectors: (name, builder, expected code) ───────────────────────────────────


def _evil_before_signed() -> Any:
    params = _params()
    return wrap_unsigned_assertion(signed_response(params, target="assertion"), params, before=True)


def _evil_after_signed() -> Any:
    params = _params()
    return wrap_unsigned_assertion(
        signed_response(params, target="assertion"), params, before=False
    )


def _signed_into_extensions() -> Any:
    params = _params()
    root = signed_response(params, target="assertion")
    return move_signed_assertion(root, params, into="extensions")


def _signed_into_object() -> Any:
    params = _params()
    root = signed_response(params, target="both")
    return move_signed_assertion(root, params, into="object")


def _duplicate_ids() -> Any:
    return duplicate_response_id(signed_response(_params()))


def _response_signed_second_assertion() -> Any:
    params = _params()
    return wrap_unsigned_assertion(signed_response(params, target="response"), params, before=False)


def _reference_to_other_id() -> Any:
    params = _params()
    root = reparse(build_response(params))
    sign_element(root, rsa_keys(), reference_uri=f"#{params.assertion_id}")
    return root


def _unsigned() -> Any:
    return reparse(build_response(_params()))


def _response_signed_assertion_swapped() -> Any:
    """Response signed, then its assertion replaced: the used assertion is not covered."""
    params = _params()
    root = signed_response(params, target="response")
    signed = assertion_of(root)
    position = root.index(signed)
    root.remove(signed)
    evil = reparse(build_response(_params(name_id="mallory@corp.example")))
    root.insert(position, assertion_of(evil))
    return root


def _sha1() -> Any:
    return signed_response(_params(), signature_method=RSA_SHA1, digest_method=DIGEST_SHA1)


def _sha1_digest_only() -> Any:
    return signed_response(_params(), digest_method=DIGEST_SHA1)


def _two_signatures() -> Any:
    root = reparse(build_response(_params()))
    sign_element(root, rsa_keys())
    sign_element(root, rsa_keys())
    return root


def _stray_signature() -> Any:
    return stray_signature(signed_response(_params(), target="assertion"), rsa_keys())


def _assertion_signed_by_other_key() -> Any:
    root = reparse(build_response(_params()))
    sign_element(assertion_of(root), rsa_keys("Attacker assertion key"))
    sign_element(root, rsa_keys())
    return root


def _unknown_certificate() -> Any:
    return signed_response(_params(), rsa_keys("Not configured"), target="assertion")


VECTORS: list[tuple[str, Callable[[], Any], str]] = [
    ("evil_assertion_before_signed", _evil_before_signed, "saml_assertion_count"),
    ("evil_assertion_after_signed", _evil_after_signed, "saml_assertion_count"),
    ("signed_assertion_in_extensions", _signed_into_extensions, "saml_assertion_count"),
    ("signed_assertion_in_object", _signed_into_object, "saml_assertion_count"),
    ("duplicate_ids", _duplicate_ids, "saml_duplicate_id"),
    ("response_signed_second_assertion", _response_signed_second_assertion, "saml_assertion_count"),
    ("reference_to_other_id", _reference_to_other_id, "saml_reference_invalid"),
    ("unsigned_response", _unsigned, "saml_signature_missing"),
    ("assertion_swapped_after_signing", _response_signed_assertion_swapped, "saml_digest_mismatch"),
    ("sha1_signature", _sha1, "saml_signature_algorithm"),
    ("sha1_digest", _sha1_digest_only, "saml_signature_algorithm"),
    (
        "exc_c14n_with_comments",
        lambda: _signed_with(c14n_method=EXC_C14N_WITH_COMMENTS),
        "saml_signature_algorithm",
    ),
    ("inclusive_c14n_11", lambda: _signed_with(c14n_method=C14N_11), "saml_signature_algorithm"),
    (
        "transform_with_comments",
        lambda: _signed_with(transforms=[saml_signature.ENVELOPED, EXC_C14N_WITH_COMMENTS]),
        "saml_transform_invalid",
    ),
    ("two_signatures_on_response", _two_signatures, "saml_signature_invalid"),
    ("stray_signature", _stray_signature, "saml_signature_unexpected"),
    ("assertion_signed_by_other_key", _assertion_signed_by_other_key, "saml_signature_invalid"),
    ("certificate_not_configured", _unknown_certificate, "saml_signature_invalid"),
]


@pytest.mark.parametrize(("name", "build", "code"), VECTORS, ids=[v[0] for v in VECTORS])
def test_wrapping_vectors_are_refused_with_a_specific_code(
    name: str, build: Callable[[], Any], code: str
) -> None:
    assert _code(build()) == code, name


def test_entity_expansion_and_external_entities_are_refused() -> None:
    assert _code(ENTITY_EXPANSION) == "saml_malformed"
    assert _code(EXTERNAL_ENTITY) == "saml_malformed"


def test_the_verifier_parser_never_expands_entities() -> None:
    parser = hardened_xml_parser()
    root = etree.fromstring(ENTITY_EXPANSION, parser=parser)
    assert "aaaaaaaaaa" not in "".join(root.itertext())
    root = etree.fromstring(EXTERNAL_ENTITY, parser=parser)
    assert "root:" not in "".join(root.itertext())


def test_comment_in_name_id_keeps_the_whole_signed_value() -> None:
    params = _params(name_id="mallory@corp.example.attacker.example")
    root = comment_in_name_id(params, rsa_keys(), split_at=len("mallory@corp.example"))
    assert b"<!--injected-->" in to_bytes(root)
    result = validate_saml_response(to_bytes(root), _ctx())
    assert result.name_id == "mallory@corp.example.attacker.example"


def test_valid_responses_still_verify_in_every_layout() -> None:
    for target in ("response", "assertion", "both"):
        result = validate_saml_response(to_bytes(signed_response(_params(), target=target)), _ctx())
        assert result.signed and result.name_id == EMAIL


# ── signxml does the verification and its subtree is what is read ─────────────


def test_signxml_verifies_and_identity_comes_from_the_verified_subtree(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Swap the verified subtree for another identity: the validator must report that one."""
    params = _params()
    root = signed_response(params, target="assertion")
    calls: list[dict[str, Any]] = []
    original = XMLVerifier.verify

    def _spy(self: XMLVerifier, data: Any, **kwargs: Any) -> Any:
        calls.append(kwargs)
        result = original(self, data, **kwargs)
        name_id = result.signed_xml.find(f".//{{{SAML_NS}}}NameID")
        name_id.text = "verified-copy@corp.example"
        return result

    monkeypatch.setattr(XMLVerifier, "verify", _spy)
    result = validate_saml_response(to_bytes(root), _ctx())
    assert result.name_id == "verified-copy@corp.example"
    assert len(calls) == 1
    config = calls[0]["expect_config"]
    assert calls[0]["id_attribute"] == "ID"
    assert config.expect_references == 1
    assert {m.name for m in config.signature_methods} == {"RSA_SHA256"}
    assert {d.name for d in config.digest_algorithms} == {"SHA256"}
    assert config.location == f"./{{{SAML_NS}}}Assertion[1]/"


def test_a_verify_result_for_another_element_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    root = signed_response(_params(), target="assertion")
    original = XMLVerifier.verify

    def _other(self: XMLVerifier, data: Any, **kwargs: Any) -> Any:
        result = original(self, data, **kwargs)
        other = etree.Element(f"{{{SAMLP_NS}}}Status")
        return VerifyResult(
            result.signed_data, other, result.signature_xml, signature_key=result.signature_key
        )

    monkeypatch.setattr(XMLVerifier, "verify", _other)
    assert _code(root) == "saml_reference_invalid"


def test_a_verify_result_for_another_signature_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    root = signed_response(_params(), target="assertion")
    original = XMLVerifier.verify

    def _other_signature(self: XMLVerifier, data: Any, **kwargs: Any) -> Any:
        result = original(self, data, **kwargs)
        value = result.signature_xml.find(f"{{{DS_NS}}}SignatureValue")
        value.text = "AAAA"
        return result

    monkeypatch.setattr(XMLVerifier, "verify", _other_signature)
    assert _code(root) == "saml_signature_invalid"


def test_a_verified_subtree_that_still_holds_its_signature_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = signed_response(_params(), target="assertion")
    original = XMLVerifier.verify

    def _keep_signature(self: XMLVerifier, data: Any, **kwargs: Any) -> Any:
        result = original(self, data, **kwargs)
        etree.SubElement(result.signed_xml, f"{{{DS_NS}}}Signature")
        return result

    monkeypatch.setattr(XMLVerifier, "verify", _keep_signature)
    assert _code(root) == "saml_signature_invalid"


def test_response_signature_must_cover_the_assertion_in_use() -> None:
    verified = etree.Element(f"{{{SAMLP_NS}}}Response")
    assertion = etree.Element(f"{{{SAML_NS}}}Assertion")
    assertion.set("ID", "_used")
    with pytest.raises(SamlValidationError) as excinfo:
        saml_validation._covered_assertion(verified, assertion)
    assert excinfo.value.code == "saml_assertion_not_signed"
    other = etree.SubElement(verified, f"{{{SAML_NS}}}Assertion")
    other.set("ID", "_other")
    with pytest.raises(SamlValidationError):
        saml_validation._covered_assertion(verified, assertion)
    other.set("ID", "_used")
    assert saml_validation._covered_assertion(verified, assertion) is other


def test_expired_pinned_certificate_still_verifies_as_in_0_9_0() -> None:
    keys = expired_rsa_keys()
    root = signed_response(_params(), keys, target="assertion")
    assert validate_saml_response(to_bytes(root), _ctx(certificates=[keys.certificate])).signed
    now = datetime.now(UTC)
    clamped = verification_time(keys.certificate, now)
    assert clamped == keys.certificate.not_valid_after_utc
    fresh = rsa_keys().certificate
    assert verification_time(fresh, now) == now
    early = fresh.not_valid_before_utc.replace(year=2000)
    assert verification_time(fresh, early) == fresh.not_valid_before_utc


def test_signature_location_selects_exactly_one_element() -> None:
    root = signed_response(_params(), target="assertion")
    assert signature_location(root) == "./"
    assert signature_location(assertion_of(root)) == f"./{{{SAML_NS}}}Assertion[1]/"


def test_unexpected_library_errors_are_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    root = signed_response(_params())

    def _boom(self: XMLVerifier, data: Any, **kwargs: Any) -> Any:
        raise etree.XMLSyntaxError("boom", 1, 1, 1)

    monkeypatch.setattr(XMLVerifier, "verify", _boom)
    assert _code(root) == "saml_signature_invalid"


# ── Over HTTP: one generic answer, the reason only in the audit log ──────────

HTTP_VECTORS = [
    ("evil_assertion_before_signed", "saml_assertion_count"),
    ("signed_assertion_in_object", "saml_assertion_count"),
    ("duplicate_ids", "saml_duplicate_id"),
    ("reference_to_other_id", "saml_reference_invalid"),
    ("assertion_swapped_after_signing", "saml_digest_mismatch"),
    ("sha1_signature", "saml_signature_algorithm"),
    ("stray_signature", "saml_signature_unexpected"),
    ("certificate_not_configured", "saml_signature_invalid"),
    ("comment_name_id_wrong_audience", "saml_audience_mismatch"),
]


def _http_vector(name: str, config: Any) -> Any:
    params = params_for_config(config, "ada@corp.example")
    if name == "evil_assertion_before_signed":
        root = signed_response(params, target="assertion")
        return wrap_unsigned_assertion(root, params, before=True)
    if name == "signed_assertion_in_object":
        return move_signed_assertion(signed_response(params, target="both"), params, into="object")
    if name == "duplicate_ids":
        return duplicate_response_id(signed_response(params))
    if name == "reference_to_other_id":
        root = reparse(build_response(params))
        sign_element(root, rsa_keys(), reference_uri=f"#{params.assertion_id}")
        return root
    if name == "assertion_swapped_after_signing":
        root = signed_response(params, target="response")
        signed = assertion_of(root)
        position = root.index(signed)
        root.remove(signed)
        evil = params_for_config(config, "mallory@corp.example")
        root.insert(position, assertion_of(reparse(build_response(evil))))
        return root
    if name == "sha1_signature":
        return signed_response(params, signature_method=RSA_SHA1, digest_method=DIGEST_SHA1)
    if name == "stray_signature":
        return stray_signature(signed_response(params, target="assertion"), rsa_keys())
    if name == "certificate_not_configured":
        return signed_response(params, rsa_keys("Not configured"), target="assertion")
    wrong = params_for_config(config, "ada@corp.example", audience="https://other-sp")
    return comment_in_name_id(wrong, rsa_keys(), split_at=3)


@pytest.mark.parametrize(("name", "reason"), HTTP_VECTORS, ids=[v[0] for v in HTTP_VECTORS])
async def test_wrapping_vectors_answer_one_generic_error_over_http(
    client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    name: str,
    reason: str,
) -> None:
    org, config = await _setup(db_session)
    response = await _post(client, org.id, to_b64(_http_vector(name, config)))
    await _assert_rejected(response, db_session, org.id, reason)
