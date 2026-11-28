"""XML signature checks for SAML responses (R09-10, 0.9.0).

A deliberately narrow XML-DSig verifier built on ``lxml`` (exclusive canonicalization) and
``cryptography``. It accepts only what SAML identity providers send for an enveloped
signature and refuses everything else:

- the ``ds:Signature`` must be a direct child of the element it signs;
- ``SignedInfo`` uses exclusive canonicalization without comments;
- the signature method is RSA with SHA-256 or SHA-512 (SHA-1 only when allowed; ECDSA with
  SHA-256 is accepted too);
- exactly one ``Reference`` whose URI is ``#`` plus the ``ID`` of the signed element;
- transforms are exactly enveloped-signature followed by exclusive canonicalization
  (``InclusiveNamespaces PrefixList`` is honoured);
- the digest is recomputed over the signed element without its signature and compared in
  constant time; the signature value is checked against configured certificates only. A
  certificate inside ``KeyInfo`` is never trusted.

Callers read data only from the element this module verified.
"""

from __future__ import annotations

import base64
import binascii
import copy
import hashlib
import hmac
import re
from collections.abc import Iterable, Sequence
from typing import Any

from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from lxml import etree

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

_SIGNATURE_HASHES: dict[str, type[hashes.HashAlgorithm]] = {
    RSA_SHA1: hashes.SHA1,
    RSA_SHA256: hashes.SHA256,
    RSA_SHA512: hashes.SHA512,
    ECDSA_SHA256: hashes.SHA256,
}
_DIGESTS: dict[str, str] = {
    DIGEST_SHA1: "sha1",
    DIGEST_SHA256: "sha256",
    DIGEST_SHA512: "sha512",
}
_SHA1_ALGORITHMS = frozenset({RSA_SHA1, DIGEST_SHA1})
_ID_ATTRIBUTES = ("ID", "Id", "id", "AssertionID")
_PEM_RE = re.compile(
    r"-----BEGIN CERTIFICATE-----(.+?)-----END CERTIFICATE-----", re.DOTALL | re.IGNORECASE
)
_CERT_SEPARATOR_RE = re.compile(r"\n\s*\n|[,;]")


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
    text = raw.strip()
    chunks: list[str] = [match.group(1) for match in _PEM_RE.finditer(text)]
    if not chunks:
        chunks = [chunk for chunk in _CERT_SEPARATOR_RE.split(text) if chunk.strip()]
    certificates: list[x509.Certificate] = []
    for chunk in chunks:
        der_b64 = "".join(chunk.split())
        try:
            der = base64.b64decode(der_b64, validate=True)
            certificates.append(x509.load_der_x509_certificate(der))
        except (binascii.Error, ValueError) as exc:
            raise SamlValidationError("saml_certificate_invalid") from exc
    return certificates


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


def _verify_value(
    certificate: x509.Certificate, algorithm: str, signature: bytes, data: bytes
) -> bool:
    hash_algorithm = _SIGNATURE_HASHES[algorithm]()
    public_key = certificate.public_key()
    try:
        if algorithm == ECDSA_SHA256:
            if not isinstance(public_key, ec.EllipticCurvePublicKey):
                return False
            half = len(signature) // 2
            if half == 0 or len(signature) % 2:
                return False
            der = encode_dss_signature(
                int.from_bytes(signature[:half], "big"), int.from_bytes(signature[half:], "big")
            )
            public_key.verify(der, data, ec.ECDSA(hash_algorithm))
            return True
        if not isinstance(public_key, rsa.RSAPublicKey):
            return False
        public_key.verify(signature, data, padding.PKCS1v15(), hash_algorithm)
        return True
    except InvalidSignature:
        return False


def verify_enveloped_signature(
    signed: Any,
    signature: Any,
    *,
    certificates: Sequence[x509.Certificate],
    allow_sha1: bool,
) -> None:
    """Check one enveloped signature over ``signed``; raise :class:`SamlValidationError`."""
    if not certificates:
        raise SamlValidationError("sso_certificate_missing")
    if signature.getparent() is not signed:
        raise SamlValidationError("saml_signature_invalid")
    signed_info = _one(signature, ds("SignedInfo"), "saml_signature_invalid")
    c14n_method = _one(signed_info, ds("CanonicalizationMethod"), "saml_signature_invalid")
    if c14n_method.get("Algorithm") != EXC_C14N:
        raise SamlValidationError("saml_signature_algorithm")
    method = _one(signed_info, ds("SignatureMethod"), "saml_signature_invalid")
    algorithm = _check_algorithm(method.get("Algorithm"), _SIGNATURE_HASHES, allow_sha1=allow_sha1)
    reference = _one(signed_info, ds("Reference"), "saml_reference_invalid")
    signed_id = element_id(signed)
    if signed_id is None or reference.get("URI") != f"#{signed_id}":
        raise SamlValidationError("saml_reference_invalid")
    prefixes = _reference_prefixes(reference)
    digest_method = _one(reference, ds("DigestMethod"), "saml_signature_invalid")
    digest_algorithm = _check_algorithm(
        digest_method.get("Algorithm"), _DIGESTS, allow_sha1=allow_sha1
    )
    digest_value_el = _one(reference, ds("DigestValue"), "saml_signature_invalid")
    try:
        expected_digest = base64.b64decode("".join(digest_value_el.itertext()).strip())
        signature_value = base64.b64decode(
            "".join(_one(signature, ds("SignatureValue"), "saml_signature_invalid").itertext())
            .strip()
            .replace("\n", "")
        )
    except (binascii.Error, ValueError) as exc:
        raise SamlValidationError("saml_signature_invalid") from exc

    actual_digest = digest(
        canonicalize_without_signature(signed, signature, prefixes), digest_algorithm
    )
    if not hmac.compare_digest(actual_digest, expected_digest):
        raise SamlValidationError("saml_digest_mismatch")

    signed_info_c14n = canonicalize(signed_info, _prefix_list(c14n_method))
    if not any(
        _verify_value(certificate, algorithm, signature_value, signed_info_c14n)
        for certificate in certificates
    ):
        raise SamlValidationError("saml_signature_invalid")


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
    "verify_enveloped_signature",
]
