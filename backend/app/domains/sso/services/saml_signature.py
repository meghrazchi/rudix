"""XML signature checks for SAML responses (R09-10, 0.9.0; signxml since R10-04, 1.0.0).

The cryptography is done by ``signxml`` (``XMLVerifier``): reference resolution, the
enveloped-signature transform, exclusive canonicalization, the digest, and the signature value
against one configured IdP certificate at a time. Before ``signxml`` runs, a narrow structure
check refuses everything SAML identity providers do not send for an enveloped signature, so the
audit log gets a precise reason:

- the ``ds:Signature`` must be the only signature that is a direct child of the element it
  signs;
- ``SignedInfo`` uses exclusive canonicalization without comments;
- the signature method is RSA with SHA-256 or SHA-512 (ECDSA with SHA-256 is accepted as in
  0.9.0; SHA-1 only when ``SSO_SAML_ALLOW_SHA1`` allows it);
- exactly one ``Reference`` whose URI is ``#`` plus the ``ID`` of the signed element;
- transforms are exactly enveloped-signature followed by exclusive canonicalization
  (``InclusiveNamespaces PrefixList`` is honoured).

A certificate inside ``KeyInfo`` is never trusted. :func:`verify_enveloped_signature` returns
the verified subtree (``VerifyResult.signed_xml``); callers read data only from that copy.
"""

from __future__ import annotations

import base64
import binascii
import copy
import hashlib
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime
from typing import Any

import cryptography.exceptions
from cryptography import x509
from lxml import etree
from signxml import (
    DigestAlgorithm,
    InvalidDigest,
    SignatureConfiguration,
    SignatureMethod,
    XMLVerifier,
)
from signxml.exceptions import SignXMLException

from app.domains.sso.services.saml_io import hardened_xml_parser

DS_NS = "http://www.w3.org/2000/09/xmldsig#"
EXC_C14N = "http://www.w3.org/2001/10/xml-exc-c14n#"
ENVELOPED = "http://www.w3.org/2000/09/xmldsig#enveloped-signature"

RSA_SHA1 = "http://www.w3.org/2000/09/xmldsig#rsa-sha1"
RSA_SHA256 = "http://www.w3.org/2001/04/xmldsig-more#rsa-sha256"
RSA_SHA512 = "http://www.w3.org/2001/04/xmldsig-more#rsa-sha512"
ECDSA_SHA256 = "http://www.w3.org/2001/04/xmldsig-more#ecdsa-sha256"

DIGEST_SHA1 = "http://www.w3.org/2000/09/xmldsig#sha1"
DIGEST_SHA256 = "http://www.w3.org/2001/04/xmlenc#sha256"
DIGEST_SHA512 = "http://www.w3.org/2001/04/xmlenc#sha512"

_SIGNATURE_METHODS: dict[str, SignatureMethod] = {
    RSA_SHA1: SignatureMethod.RSA_SHA1,
    RSA_SHA256: SignatureMethod.RSA_SHA256,
    RSA_SHA512: SignatureMethod.RSA_SHA512,
    ECDSA_SHA256: SignatureMethod.ECDSA_SHA256,
}
_DIGESTS: dict[str, str] = {
    DIGEST_SHA1: "sha1",
    DIGEST_SHA256: "sha256",
    DIGEST_SHA512: "sha512",
}
_DIGEST_ALGORITHMS: dict[str, DigestAlgorithm] = {
    DIGEST_SHA1: DigestAlgorithm.SHA1,
    DIGEST_SHA256: DigestAlgorithm.SHA256,
    DIGEST_SHA512: DigestAlgorithm.SHA512,
}
_SHA1_ALGORITHMS = frozenset({RSA_SHA1, DIGEST_SHA1})
_ID_ATTRIBUTES = ("ID", "Id", "id", "AssertionID")
_PEM_BEGIN = "-----BEGIN CERTIFICATE-----"
_PEM_END = "-----END CERTIFICATE-----"
# Upper-cases ASCII letters only, so indices in the folded copy match the original text.
_ASCII_UPPER = str.maketrans("abcdefghijklmnopqrstuvwxyz", "ABCDEFGHIJKLMNOPQRSTUVWXYZ")
# The admin API accepts at most 64 KiB; rotation needs a handful of certificates.
MAX_CERTIFICATE_TEXT_LENGTH = 65536
MAX_CERTIFICATES = 16


class SamlValidationError(Exception):
    """A SAML response was refused. ``code`` is safe for audit metadata; never shown to users."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def ds(tag: str) -> str:
    return f"{{{DS_NS}}}{tag}"


# ── Certificates ──────────────────────────────────────────────────────────────


def load_certificates(raw: str | None) -> list[x509.Certificate]:
    """Parse one or more PEM or base64 DER certificates (rotation keeps several).

    Raises :class:`SamlValidationError` (``saml_certificate_invalid``) when any entry cannot
    be read, so a half-broken configuration is noticed instead of silently ignored.
    """
    if raw is None or not raw.strip():
        return []
    if len(raw) > MAX_CERTIFICATE_TEXT_LENGTH:
        raise SamlValidationError("saml_certificate_invalid")
    text = raw.strip()
    chunks = _pem_bodies(text) or _bare_base64_chunks(text)
    if len(chunks) > MAX_CERTIFICATES:
        raise SamlValidationError("saml_certificate_invalid")
    certificates: list[x509.Certificate] = []
    for chunk in chunks:
        der_b64 = "".join(chunk.split())
        try:
            der = base64.b64decode(der_b64, validate=True)
            certificates.append(x509.load_der_x509_certificate(der))
        except (binascii.Error, ValueError) as exc:
            raise SamlValidationError("saml_certificate_invalid") from exc
    return certificates


def _pem_bodies(text: str) -> list[str]:
    """Bodies between BEGIN/END CERTIFICATE markers (case-insensitive), in one linear scan.

    Each marker search starts where the previous one ended, so no character is scanned twice;
    a BEGIN without a later END ends the scan (nothing after it can close a block).
    """
    folded = text.translate(_ASCII_UPPER)
    bodies: list[str] = []
    position = 0
    while True:
        begin = folded.find(_PEM_BEGIN, position)
        if begin == -1:
            break
        body_start = begin + len(_PEM_BEGIN)
        # At least one body character, as before: an END directly after BEGIN does not close.
        end = folded.find(_PEM_END, body_start + 1)
        if end == -1:
            break
        bodies.append(text[body_start:end])
        if len(bodies) > MAX_CERTIFICATES:
            break
        position = end + len(_PEM_END)
    return bodies


def _bare_base64_chunks(text: str) -> list[str]:
    """Base64 DER entries separated by a comma, a semicolon or a blank line."""
    chunks: list[str] = []
    for part in text.replace(";", ",").split(","):
        current: list[str] = []
        for line in part.split("\n"):
            if line.strip():
                current.append(line)
            elif current:
                chunks.append("\n".join(current))
                current = []
        if current:
            chunks.append("\n".join(current))
    return chunks


def certificate_count(raw: str | None) -> int | None:
    """Number of readable certificates, ``None`` when the configured value is unreadable."""
    try:
        return len(load_certificates(raw))
    except SamlValidationError:
        return None


# ── Canonicalization (shared by the verifier and the test signer) ─────────────


def _prefix_list(parent: Any) -> list[str] | None:
    """``InclusiveNamespaces PrefixList`` of a c14n method or transform element."""
    inclusive = parent.find(f"{{{EXC_C14N}}}InclusiveNamespaces")
    if inclusive is None:
        return None
    prefixes = [p for p in (inclusive.get("PrefixList") or "").split() if p]
    return ["" if p == "#default" else p for p in prefixes] or None


def canonicalize(element: Any, prefixes: Sequence[str] | None = None) -> bytes:
    """Exclusive c14n without comments, in place (ancestors' namespaces stay in scope)."""
    result: bytes = etree.tostring(
        element,
        method="c14n",
        exclusive=True,
        with_comments=False,
        inclusive_ns_prefixes=list(prefixes) if prefixes else None,
    )
    return result


def _index_path(element: Any) -> list[int]:
    """Child positions from the document element down to ``element``."""
    path: list[int] = []
    current = element
    parent = current.getparent()
    while parent is not None:
        path.append(parent.index(current))
        current, parent = parent, parent.getparent()
    path.reverse()
    return path


def _follow(root: Any, path: Sequence[int]) -> Any:
    current = root
    for position in path:
        current = current[position]
    return current


def canonicalize_without_signature(
    signed: Any, signature: Any, prefixes: Sequence[str] | None = None
) -> bytes:
    """Apply the enveloped-signature transform, then exclusive c14n, on a copy of the tree.

    The whole document is copied (not only the element) so namespaces declared on ancestors
    remain in scope for ``InclusiveNamespaces``; the signature's tail text is kept, as the
    transform removes only the element.
    """
    root_copy = copy.deepcopy(signed.getroottree().getroot())
    signed_copy = _follow(root_copy, _index_path(signed))
    signature_copy = _follow(root_copy, _index_path(signature))
    tail = signature_copy.tail
    previous = signature_copy.getprevious()
    if tail:
        if previous is not None:
            previous.tail = (previous.tail or "") + tail
        else:
            signed_copy.text = (signed_copy.text or "") + tail
    signed_copy.remove(signature_copy)
    return canonicalize(signed_copy, prefixes)


def digest(data: bytes, algorithm_uri: str) -> bytes:
    return hashlib.new(_DIGESTS[algorithm_uri], data).digest()


# ── Structure checks ──────────────────────────────────────────────────────────


def element_id(element: Any) -> str | None:
    value = element.get("ID")
    return value if value else None


def reject_duplicate_ids(root: Any) -> None:
    """Refuse any document where two elements share an identifier value."""
    seen: set[str] = set()
    for element in root.iter():
        if not isinstance(element.tag, str):
            continue
        for name in _ID_ATTRIBUTES:
            value = element.get(name)
            if value is None:
                continue
            if value in seen:
                raise SamlValidationError("saml_duplicate_id")
            seen.add(value)


def direct_signature(element: Any) -> Any | None:
    """The ``ds:Signature`` that is a direct child of ``element`` (at most one allowed)."""
    signatures = element.findall(ds("Signature"))
    if len(signatures) > 1:
        raise SamlValidationError("saml_signature_invalid")
    return signatures[0] if signatures else None


def _one(parent: Any, tag: str, code: str) -> Any:
    found = parent.findall(tag)
    if len(found) != 1:
        raise SamlValidationError(code)
    return found[0]


def _check_algorithm(uri: str | None, allowed: Iterable[str], *, allow_sha1: bool) -> str:
    if uri is None or uri not in allowed:
        raise SamlValidationError("saml_signature_algorithm")
    if uri in _SHA1_ALGORITHMS and not allow_sha1:
        raise SamlValidationError("saml_signature_algorithm")
    return uri


def _reference_prefixes(reference: Any) -> list[str] | None:
    transforms_el = reference.find(ds("Transforms"))
    transforms = [] if transforms_el is None else transforms_el.findall(ds("Transform"))
    algorithms = [t.get("Algorithm") for t in transforms]
    if algorithms != [ENVELOPED, EXC_C14N]:
        raise SamlValidationError("saml_transform_invalid")
    return _prefix_list(transforms[1])


# ── Verification ──────────────────────────────────────────────────────────────

# Errors signxml (or lxml and cryptography underneath it) raises for a document it refuses.
_VERIFY_ERRORS: tuple[type[BaseException], ...] = (
    SignXMLException,
    cryptography.exceptions.InvalidSignature,
    etree.LxmlError,
    ValueError,
    TypeError,
    KeyError,
    IndexError,
)


def signature_location(signed: Any) -> str:
    """ElementPath from the document element to ``signed``, as signxml's ``location``.

    Each step names the tag and its position among same-tag siblings, so the path selects
    exactly ``signed`` and signxml cannot pick up a signature elsewhere in the document.
    """
    steps: list[str] = []
    current = signed
    parent = current.getparent()
    while parent is not None:
        same_tag = [child for child in parent if child.tag == current.tag]
        steps.append(f"{current.tag}[{same_tag.index(current) + 1}]")
        current, parent = parent, parent.getparent()
    steps.reverse()
    return "./" + "".join(f"{step}/" for step in steps)


def verification_time(certificate: x509.Certificate, now: datetime) -> datetime:
    """``now`` kept inside the certificate's validity period.

    The configured certificate is a pinned key (as in 0.9.0): its validity dates are not a
    trust decision, so an IdP that keeps signing with an expired self-signed certificate is
    not cut off by the library swap. Rotation is handled by configuring several certificates.
    """
    start, end = certificate.not_valid_before_utc, certificate.not_valid_after_utc
    return min(max(now, start), end)


def signature_configuration(
    *, algorithm: str, digest_algorithm: str, location: str, certificate: x509.Certificate
) -> SignatureConfiguration:
    """What signxml must find: one reference, the pre-checked algorithms, one location."""
    return SignatureConfiguration(
        require_x509=True,
        location=location,
        expect_references=1,
        signature_methods=frozenset({_SIGNATURE_METHODS[algorithm]}),
        digest_algorithms=frozenset({_DIGEST_ALGORITHMS[digest_algorithm]}),
        ignore_ambiguous_key_info=False,
        verification_time=verification_time(certificate, datetime.now(UTC)),
    )


def _compact_text(element: Any) -> str:
    return "".join("".join(element.itertext()).split())


def _check_structure(signed: Any, signature: Any, *, allow_sha1: bool) -> tuple[str, str, str]:
    """Structure and algorithm checks; return ``(signed_id, signature_alg, digest_alg)``."""
    if signature.getparent() is not signed or len(signed.findall(ds("Signature"))) != 1:
        raise SamlValidationError("saml_signature_invalid")
    signed_info = _one(signature, ds("SignedInfo"), "saml_signature_invalid")
    c14n_method = _one(signed_info, ds("CanonicalizationMethod"), "saml_signature_invalid")
    if c14n_method.get("Algorithm") != EXC_C14N:
        raise SamlValidationError("saml_signature_algorithm")
    method = _one(signed_info, ds("SignatureMethod"), "saml_signature_invalid")
    algorithm = _check_algorithm(method.get("Algorithm"), _SIGNATURE_METHODS, allow_sha1=allow_sha1)
    reference = _one(signed_info, ds("Reference"), "saml_reference_invalid")
    signed_id = element_id(signed)
    if signed_id is None or reference.get("URI") != f"#{signed_id}":
        raise SamlValidationError("saml_reference_invalid")
    _reference_prefixes(reference)
    digest_method = _one(reference, ds("DigestMethod"), "saml_signature_invalid")
    digest_algorithm = _check_algorithm(
        digest_method.get("Algorithm"), _DIGESTS, allow_sha1=allow_sha1
    )
    digest_value_el = _one(reference, ds("DigestValue"), "saml_signature_invalid")
    signature_value_el = _one(signature, ds("SignatureValue"), "saml_signature_invalid")
    try:
        base64.b64decode(_compact_text(digest_value_el), validate=True)
        base64.b64decode(_compact_text(signature_value_el), validate=True)
    except (binascii.Error, ValueError) as exc:
        raise SamlValidationError("saml_signature_invalid") from exc
    return signed_id, algorithm, digest_algorithm


def verified_subtree(result: Any, signed: Any, signed_id: str, signature: Any) -> Any:
    """``VerifyResult.signed_xml`` after checking it is the element and signature expected."""
    signed_xml = getattr(result, "signed_xml", None)
    if signed_xml is None or signed_xml.tag != signed.tag or element_id(signed_xml) != signed_id:
        raise SamlValidationError("saml_reference_invalid")
    verified_value = result.signature_xml.find(ds("SignatureValue"))
    expected_value = signature.find(ds("SignatureValue"))
    if verified_value is None or _compact_text(verified_value) != _compact_text(expected_value):
        raise SamlValidationError("saml_signature_invalid")
    if signed_xml.find(ds("Signature")) is not None:
        raise SamlValidationError("saml_signature_invalid")
    return signed_xml


def verify_enveloped_signature(
    signed: Any,
    signature: Any,
    *,
    certificates: Sequence[x509.Certificate],
    allow_sha1: bool,
) -> Any:
    """Check one enveloped signature over ``signed`` with signxml; return the verified copy.

    Each configured certificate is tried in turn (rotation keeps several). Raises
    :class:`SamlValidationError`: ``saml_digest_mismatch`` when a configured key signed the
    ``SignedInfo`` but the content changed, ``saml_signature_invalid`` otherwise.
    """
    if not certificates:
        raise SamlValidationError("sso_certificate_missing")
    signed_id, algorithm, digest_algorithm = _check_structure(
        signed, signature, allow_sha1=allow_sha1
    )
    root = signed.getroottree().getroot()
    location = signature_location(signed)
    reason = "saml_signature_invalid"
    for certificate in certificates:
        config = signature_configuration(
            algorithm=algorithm,
            digest_algorithm=digest_algorithm,
            location=location,
            certificate=certificate,
        )
        try:
            result = XMLVerifier().verify(
                root,
                x509_cert=certificate,
                parser=hardened_xml_parser(),
                id_attribute="ID",
                expect_config=config,
            )
        except InvalidDigest:
            reason = "saml_digest_mismatch"
            continue
        except _VERIFY_ERRORS:
            continue
        return verified_subtree(result, signed, signed_id, signature)
    raise SamlValidationError(reason)


__all__ = [
    "DIGEST_SHA1",
    "DIGEST_SHA256",
    "DIGEST_SHA512",
    "DS_NS",
    "ECDSA_SHA256",
    "ENVELOPED",
    "EXC_C14N",
    "RSA_SHA1",
    "RSA_SHA256",
    "RSA_SHA512",
    "SamlValidationError",
    "canonicalize",
    "canonicalize_without_signature",
    "certificate_count",
    "digest",
    "direct_signature",
    "ds",
    "element_id",
    "load_certificates",
    "reject_duplicate_ids",
    "signature_configuration",
    "signature_location",
    "verification_time",
    "verified_subtree",
    "verify_enveloped_signature",
]
