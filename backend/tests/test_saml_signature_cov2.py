"""SAML signature structure checks and canonicalisation edge cases (hand-built XML)."""

from __future__ import annotations

import hashlib
from typing import Any

import pytest
from lxml import etree

from app.domains.sso.services import saml_signature as sig
from app.domains.sso.services.saml_signature import SamlValidationError

DS = sig.DS_NS


def _signature_xml(
    *,
    digest_value: str = "AAAA",
    signature_value: str = "AAAA",
    reference_uri: str = "#a1",
) -> str:
    return f"""
<ds:Signature xmlns:ds="{DS}">
  <ds:SignedInfo>
    <ds:CanonicalizationMethod Algorithm="{sig.EXC_C14N}"/>
    <ds:SignatureMethod Algorithm="{sig.RSA_SHA256}"/>
    <ds:Reference URI="{reference_uri}">
      <ds:Transforms>
        <ds:Transform Algorithm="{sig.ENVELOPED}"/>
        <ds:Transform Algorithm="{sig.EXC_C14N}"/>
      </ds:Transforms>
      <ds:DigestMethod Algorithm="{sig.DIGEST_SHA256}"/>
      <ds:DigestValue>{digest_value}</ds:DigestValue>
    </ds:Reference>
  </ds:SignedInfo>
  <ds:SignatureValue>{signature_value}</ds:SignatureValue>
</ds:Signature>"""


def _signed(**kwargs: Any) -> tuple[Any, Any]:
    xml = f'<Assertion xmlns="urn:x" ID="a1">{_signature_xml(**kwargs)}</Assertion>'
    root = etree.fromstring(xml.encode())
    return root, root.find(sig.ds("Signature"))


def test_check_structure_accepts_well_formed_signature() -> None:
    signed, signature = _signed()
    assert sig._check_structure(signed, signature, allow_sha1=False) == (
        "a1",
        sig.RSA_SHA256,
        sig.DIGEST_SHA256,
    )


@pytest.mark.parametrize("field", ["digest_value", "signature_value"])
def test_check_structure_rejects_invalid_base64(field: str) -> None:
    signed, signature = _signed(**{field: "***not base64***"})
    with pytest.raises(SamlValidationError) as info:
        sig._check_structure(signed, signature, allow_sha1=False)
    assert info.value.code == "saml_signature_invalid"


def test_check_structure_requires_exactly_one_signed_info() -> None:
    signed, signature = _signed()
    signature.remove(signature.find(sig.ds("SignedInfo")))
    with pytest.raises(SamlValidationError) as info:
        sig._check_structure(signed, signature, allow_sha1=False)
    assert info.value.code == "saml_signature_invalid"


def test_check_algorithm_rejects_missing_unknown_and_sha1_when_disallowed() -> None:
    allowed = {sig.RSA_SHA256, sig.RSA_SHA1}
    for uri in (None, "http://example.com/unknown"):
        with pytest.raises(SamlValidationError) as info:
            sig._check_algorithm(uri, allowed, allow_sha1=True)
        assert info.value.code == "saml_signature_algorithm"
    with pytest.raises(SamlValidationError):
        sig._check_algorithm(sig.RSA_SHA1, allowed, allow_sha1=False)
    assert sig._check_algorithm(sig.RSA_SHA1, allowed, allow_sha1=True) == sig.RSA_SHA1


def test_digest_uses_named_algorithm() -> None:
    assert sig.digest(b"abc", sig.DIGEST_SHA256) == hashlib.sha256(b"abc").digest()
    assert sig.digest(b"abc", sig.DIGEST_SHA1) == hashlib.sha1(b"abc").digest()


def test_duplicate_ids_ignore_comments_and_detect_reuse() -> None:
    ok = etree.fromstring(b'<r ID="1"><!-- ID="1" --><c Id="2"/><d id="3"/></r>')
    sig.reject_duplicate_ids(ok)
    dup = etree.fromstring(b'<r ID="1"><c Id="1"/></r>')
    with pytest.raises(SamlValidationError) as info:
        sig.reject_duplicate_ids(dup)
    assert info.value.code == "saml_duplicate_id"


def test_direct_signature_rejects_more_than_one() -> None:
    root = etree.fromstring(f'<a xmlns:ds="{DS}"><ds:Signature/><ds:Signature/></a>'.encode())
    with pytest.raises(SamlValidationError) as info:
        sig.direct_signature(root)
    assert info.value.code == "saml_signature_invalid"
    assert sig.direct_signature(etree.fromstring(b"<a/>")) is None


def test_canonicalize_without_signature_keeps_tail_text_of_first_child() -> None:
    xml = f'<a xmlns:ds="{DS}">lead<ds:Signature>x</ds:Signature>tail</a>'
    root = etree.fromstring(xml.encode())
    signature = root.find(sig.ds("Signature"))
    out = sig.canonicalize_without_signature(root, signature)
    # No previous sibling: the signature's tail joins the parent's own text.
    assert out == b"<a>leadtail</a>"


def test_canonicalize_without_signature_appends_tail_to_previous_sibling() -> None:
    xml = f'<a xmlns:ds="{DS}"><b>one</b>x<ds:Signature/>y</a>'
    root = etree.fromstring(xml.encode())
    signature = root.find(sig.ds("Signature"))
    out = sig.canonicalize_without_signature(root, signature)
    assert out == b"<a><b>one</b>xy</a>"
