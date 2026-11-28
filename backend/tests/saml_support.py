"""SAML test fixtures: IdP-shaped responses signed with keys generated at test time (R09-10).

Real identity providers are not reachable from the test suite. These builders produce
responses shaped like the documented payloads of Okta, Microsoft Entra ID, and Google
Workspace (namespace prefixes, attribute names, timestamp precision, which element is signed)
and sign them with an RSA (or EC) key and a self-signed certificate created by
``cryptography``. Signing uses the same canonicalization primitives as the verifier
(``saml_signature.canonicalize*``), so a mismatch between them would fail every valid case.

Nothing here is a real IdP vector; see docs/30 for the gap.
"""

from __future__ import annotations

import base64
import hashlib
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from typing import Any, Literal
from uuid import uuid4

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.x509.oid import NameOID
from lxml import etree

from app.domains.sso.services.saml_signature import (
    DIGEST_SHA256,
    DS_NS,
    ECDSA_SHA256,
    ENVELOPED,
    EXC_C14N,
    RSA_SHA1,
    RSA_SHA256,
    RSA_SHA512,
    canonicalize,
    canonicalize_without_signature,
)

SAML_NS = "urn:oasis:names:tc:SAML:2.0:assertion"
SAMLP_NS = "urn:oasis:names:tc:SAML:2.0:protocol"
XS_NS = "http://www.w3.org/2001/XMLSchema"
XSI_NS = "http://www.w3.org/2001/XMLSchema-instance"
BEARER = "urn:oasis:names:tc:SAML:2.0:cm:bearer"
SUCCESS = "urn:oasis:names:tc:SAML:2.0:status:Success"
EMAIL_FORMAT = "urn:oasis:names:tc:SAML:1.1:nameid-format:emailAddress"

Flavor = Literal["okta", "entra", "google"]
SignTarget = Literal["response", "assertion", "both", "none"]

_HASHES: dict[str, type[hashes.HashAlgorithm]] = {
    RSA_SHA1: hashes.SHA1,
    RSA_SHA256: hashes.SHA256,
    RSA_SHA512: hashes.SHA512,
    ECDSA_SHA256: hashes.SHA256,
}
_DIGEST_NAMES = {
    "http://www.w3.org/2000/09/xmldsig#sha1": "sha1",
    DIGEST_SHA256: "sha256",
    "http://www.w3.org/2001/04/xmlenc#sha512": "sha512",
}


@dataclass(frozen=True)
class IdpKeys:
    private_key: Any
    certificate: x509.Certificate

    @property
    def cert_pem(self) -> str:
        return self.certificate.public_bytes(serialization.Encoding.PEM).decode("ascii")

    @property
    def cert_b64(self) -> str:
        der = self.certificate.public_bytes(serialization.Encoding.DER)
        return base64.b64encode(der).decode("ascii")


def _certificate(private_key: Any, common_name: str) -> x509.Certificate:
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common_name)])
    now = datetime.now(UTC)
    return (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(private_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=365))
        .sign(private_key, hashes.SHA256())
    )


@lru_cache(maxsize=8)
def rsa_keys(common_name: str = "Rudix Test IdP") -> IdpKeys:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return IdpKeys(private_key=key, certificate=_certificate(key, common_name))


@lru_cache(maxsize=2)
def ec_keys(common_name: str = "Rudix Test EC IdP") -> IdpKeys:
    key = ec.generate_private_key(ec.SECP256R1())
    return IdpKeys(private_key=key, certificate=_certificate(key, common_name))


@dataclass
class SamlParams:
    """What the test response asserts; defaults describe a valid SP-initiated sign-in."""

    sp_entity_id: str
    acs_url: str
    idp_entity_id: str
    name_id: str
    attributes: dict[str, list[str]] = field(default_factory=dict)
    in_response_to: str | None = None
    now: datetime = field(default_factory=lambda: datetime.now(UTC))
    not_before: timedelta = timedelta(minutes=-1)
    not_on_or_after: timedelta = timedelta(minutes=5)
    confirmation_not_on_or_after: timedelta = timedelta(minutes=5)
    assertion_id: str = field(default_factory=lambda: "_a" + uuid4().hex)
    response_id: str = field(default_factory=lambda: "_r" + uuid4().hex)
    destination: str | None = "__acs__"
    audience: str | None = None
    recipient: str | None = None
    response_issuer: str | None = "__idp__"
    status: str = SUCCESS


def _instant(value: datetime, flavor: Flavor) -> str:
    utc = value.astimezone(UTC)
    if flavor == "entra":
        # Entra ID emits seven fractional digits.
        return utc.strftime("%Y-%m-%dT%H:%M:%S.") + f"{utc.microsecond:06d}0Z"
    if flavor == "okta":
        return utc.strftime("%Y-%m-%dT%H:%M:%S.") + f"{utc.microsecond // 1000:03d}Z"
    return utc.strftime("%Y-%m-%dT%H:%M:%SZ")


def _prefixes(flavor: Flavor) -> tuple[str | None, str | None]:
    """(protocol prefix, assertion prefix); ``None`` means a default namespace."""
    if flavor == "entra":
        return "samlp", None
    return "saml2p", "saml2"


def _q(ns: str, tag: str) -> str:
    return f"{{{ns}}}{tag}"


def build_response(params: SamlParams, flavor: Flavor = "okta") -> Any:
    """An unsigned SAML Response element shaped like the IdP's documented output."""
    p_prefix, a_prefix = _prefixes(flavor)
    nsmap: dict[str | None, str] = {p_prefix: SAMLP_NS}
    if flavor == "okta":
        nsmap["xs"] = XS_NS
    root = etree.Element(_q(SAMLP_NS, "Response"), nsmap=nsmap)
    root.set("ID", params.response_id)
    root.set("Version", "2.0")
    root.set("IssueInstant", _instant(params.now, flavor))
    destination = params.acs_url if params.destination == "__acs__" else params.destination
    if destination is not None:
        root.set("Destination", destination)
    if params.in_response_to is not None:
        root.set("InResponseTo", params.in_response_to)
    response_issuer = (
        params.idp_entity_id if params.response_issuer == "__idp__" else params.response_issuer
    )
    a_nsmap: dict[str | None, str] = {a_prefix: SAML_NS}
    if response_issuer is not None:
        issuer = etree.SubElement(root, _q(SAML_NS, "Issuer"), nsmap=a_nsmap)
        issuer.text = response_issuer
    status = etree.SubElement(root, _q(SAMLP_NS, "Status"))
    etree.SubElement(status, _q(SAMLP_NS, "StatusCode")).set("Value", params.status)
    root.append(build_assertion(params, flavor))
    return root


def build_assertion(params: SamlParams, flavor: Flavor = "okta") -> Any:
    _, a_prefix = _prefixes(flavor)
    nsmap: dict[str | None, str] = {a_prefix: SAML_NS}
    if flavor == "google":
        nsmap["xsi"] = XSI_NS
    assertion = etree.Element(_q(SAML_NS, "Assertion"), nsmap=nsmap)
    assertion.set("ID", params.assertion_id)
    assertion.set("Version", "2.0")
    assertion.set("IssueInstant", _instant(params.now, flavor))
    etree.SubElement(assertion, _q(SAML_NS, "Issuer")).text = params.idp_entity_id
    subject = etree.SubElement(assertion, _q(SAML_NS, "Subject"))
    name_id = etree.SubElement(subject, _q(SAML_NS, "NameID"))
    name_id.set("Format", EMAIL_FORMAT)
    name_id.text = params.name_id
    confirmation = etree.SubElement(subject, _q(SAML_NS, "SubjectConfirmation"))
    confirmation.set("Method", BEARER)
    data = etree.SubElement(confirmation, _q(SAML_NS, "SubjectConfirmationData"))
    data.set("NotOnOrAfter", _instant(params.now + params.confirmation_not_on_or_after, flavor))
    data.set("Recipient", params.recipient or params.acs_url)
    if params.in_response_to is not None:
        data.set("InResponseTo", params.in_response_to)
    conditions = etree.SubElement(assertion, _q(SAML_NS, "Conditions"))
    conditions.set("NotBefore", _instant(params.now + params.not_before, flavor))
    conditions.set("NotOnOrAfter", _instant(params.now + params.not_on_or_after, flavor))
    restriction = etree.SubElement(conditions, _q(SAML_NS, "AudienceRestriction"))
    etree.SubElement(restriction, _q(SAML_NS, "Audience")).text = (
        params.audience or params.sp_entity_id
    )
    statement = etree.SubElement(assertion, _q(SAML_NS, "AuthnStatement"))
    statement.set("AuthnInstant", _instant(params.now, flavor))
    statement.set("SessionIndex", "_s" + uuid4().hex)
    context = etree.SubElement(statement, _q(SAML_NS, "AuthnContext"))
    etree.SubElement(
        context, _q(SAML_NS, "AuthnContextClassRef")
    ).text = "urn:oasis:names:tc:SAML:2.0:ac:classes:PasswordProtectedTransport"
    if params.attributes:
        attr_statement = etree.SubElement(assertion, _q(SAML_NS, "AttributeStatement"))
        for name, values in params.attributes.items():
            attribute = etree.SubElement(attr_statement, _q(SAML_NS, "Attribute"))
            attribute.set("Name", name)
            if flavor == "okta":
                attribute.set("NameFormat", "urn:oasis:names:tc:SAML:2.0:attrname-format:basic")
            for value in values:
                value_el = etree.SubElement(attribute, _q(SAML_NS, "AttributeValue"))
                if flavor == "okta":
                    value_el.set(f"{{{XSI_NS}}}type", "xs:string")
                value_el.text = value
    return assertion


def okta_params(**kwargs: Any) -> dict[str, list[str]]:
    """Okta attribute statements as configured in the Okta SAML app (firstName, ...)."""
    email = kwargs["email"]
    return {
        "email": [email],
        "firstName": [kwargs.get("first_name", "Ada")],
        "lastName": [kwargs.get("last_name", "Lovelace")],
    }


def entra_attributes(
    email: str, *, given: str = "Ada", surname: str = "Lovelace"
) -> dict[str, list[str]]:
    """Microsoft Entra ID default claims (WS-Federation claim URIs)."""
    claims = "http://schemas.xmlsoap.org/ws/2005/05/identity/claims"
    return {
        "http://schemas.microsoft.com/identity/claims/tenantid": [str(uuid4())],
        "http://schemas.microsoft.com/identity/claims/objectidentifier": [str(uuid4())],
        "http://schemas.microsoft.com/identity/claims/displayname": [f"{given} {surname}"],
        f"{claims}/givenname": [given],
        f"{claims}/surname": [surname],
        f"{claims}/emailaddress": [email],
        f"{claims}/name": [email],
    }


def google_attributes(email: str) -> dict[str, list[str]]:
    """Google Workspace custom attribute mapping (Primary email, First name, Last name)."""
    return {"email": [email], "firstName": ["Ada"], "lastName": ["Lovelace"]}


def attributes_for(flavor: Flavor, email: str) -> dict[str, list[str]]:
    if flavor == "entra":
        return entra_attributes(email)
    if flavor == "google":
        return google_attributes(email)
    return okta_params(email=email)


def _ds(tag: str) -> str:
    return f"{{{DS_NS}}}{tag}"


def sign_element(
    element: Any,
    keys: IdpKeys,
    *,
    signature_method: str = RSA_SHA256,
    digest_method: str = DIGEST_SHA256,
    prefixes: list[str] | None = None,
    reference_uri: str | None = None,
    transforms: list[str] | None = None,
    c14n_method: str = EXC_C14N,
    tail: str | None = None,
) -> Any:
    """Insert an enveloped signature after the element's Issuer and fill it in place.

    ``tail`` puts whitespace after the signature (pretty-printed IdP output); the digest
    keeps it, as the enveloped transform removes only the element.
    """
    signature = etree.Element(_ds("Signature"), nsmap={"ds": DS_NS})
    signed_info = etree.SubElement(signature, _ds("SignedInfo"))
    etree.SubElement(signed_info, _ds("CanonicalizationMethod")).set("Algorithm", c14n_method)
    etree.SubElement(signed_info, _ds("SignatureMethod")).set("Algorithm", signature_method)
    reference = etree.SubElement(signed_info, _ds("Reference"))
    reference.set("URI", reference_uri if reference_uri is not None else f"#{element.get('ID')}")
    transforms_el = etree.SubElement(reference, _ds("Transforms"))
    for algorithm in transforms or [ENVELOPED, EXC_C14N]:
        transform = etree.SubElement(transforms_el, _ds("Transform"))
        transform.set("Algorithm", algorithm)
        if algorithm == EXC_C14N and prefixes:
            inclusive = etree.SubElement(
                transform, f"{{{EXC_C14N}}}InclusiveNamespaces", nsmap={"ec": EXC_C14N}
            )
            inclusive.set("PrefixList", " ".join(prefixes))
    etree.SubElement(reference, _ds("DigestMethod")).set("Algorithm", digest_method)
    digest_value = etree.SubElement(reference, _ds("DigestValue"))
    signature_value = etree.SubElement(signature, _ds("SignatureValue"))
    key_info = etree.SubElement(signature, _ds("KeyInfo"))
    x509_data = etree.SubElement(key_info, _ds("X509Data"))
    etree.SubElement(x509_data, _ds("X509Certificate")).text = keys.cert_b64

    issuer = element.find(f"{{{SAML_NS}}}Issuer")
    if issuer is not None:
        issuer.addnext(signature)
    else:
        element.insert(0, signature)
    signature.tail = tail

    target = element
    if reference_uri is not None and reference_uri.startswith("#"):
        found = element.getroottree().getroot().xpath("//*[@ID=$id]", id=reference_uri[1:])
        target = found[0] if found else element
    c14n = (
        canonicalize_without_signature(target, signature, prefixes)
        if target is element
        else (canonicalize(target, prefixes))
    )
    digest_value.text = base64.b64encode(
        hashlib.new(_DIGEST_NAMES[digest_method], c14n).digest()
    ).decode("ascii")
    signed_info_c14n = canonicalize(signed_info)
    hash_algorithm = _HASHES[signature_method]()
    if signature_method == ECDSA_SHA256:
        der = keys.private_key.sign(signed_info_c14n, ec.ECDSA(hash_algorithm))
        r, s = decode_dss_signature(der)
        raw = r.to_bytes(32, "big") + s.to_bytes(32, "big")
    else:
        raw = keys.private_key.sign(signed_info_c14n, padding.PKCS1v15(), hash_algorithm)
    signature_value.text = base64.b64encode(raw).decode("ascii")
    return signature


def reparse(root: Any) -> Any:
    """Serialize and parse again, so signing sees the namespace layout a verifier will see.

    A tree built element by element keeps namespace declarations where lxml created them;
    exclusive c14n with ``InclusiveNamespaces`` on such a tree can differ from the same
    document parsed from bytes, as an IdP's would be.
    """
    return etree.fromstring(etree.tostring(root))


def assertion_of(root: Any) -> Any:
    return root.find(f"{{{SAML_NS}}}Assertion")


def signed_response(
    params: SamlParams,
    keys: IdpKeys | None = None,
    *,
    flavor: Flavor = "okta",
    target: SignTarget = "response",
    signature_method: str = RSA_SHA256,
    digest_method: str = DIGEST_SHA256,
) -> Any:
    """Build and sign a response the way the IdP flavor usually does (prefix lists for Okta)."""
    keys = keys or rsa_keys()
    root = reparse(build_response(params, flavor))
    prefixes = ["xs"] if flavor == "okta" else None
    if target in ("assertion", "both"):
        sign_element(
            assertion_of(root),
            keys,
            signature_method=signature_method,
            digest_method=digest_method,
            prefixes=prefixes,
        )
    if target in ("response", "both"):
        sign_element(
            root,
            keys,
            signature_method=signature_method,
            digest_method=digest_method,
            prefixes=prefixes,
        )
    return root


def to_bytes(root: Any) -> bytes:
    data: bytes = etree.tostring(root, xml_declaration=True, encoding="UTF-8")
    return data


def to_b64(root: Any) -> str:
    return base64.b64encode(to_bytes(root)).decode("ascii")


# ── Database helpers for the HTTP tests ───────────────────────────────────────

TEST_IDP_ENTITY_ID = "https://idp.example.com"


async def seed_sso_config(
    db_session: Any,
    organization_id: Any,
    *,
    domain: str | None = None,
    certificate: str | None = "__default__",
    enabled: bool = True,
) -> Any:
    """An enabled SAML configuration with the test IdP certificate (per-organisation SP)."""
    from app.models.org_sso_config import OrgSSOConfig

    config = OrgSSOConfig(
        organization_id=organization_id,
        sso_type="saml",
        domain=domain or f"sso-{uuid4().hex[:8]}.example",
        enabled=enabled,
        idp_sso_url="https://idp.example.com/sso",
        idp_entity_id=TEST_IDP_ENTITY_ID,
        idp_certificate=rsa_keys().cert_pem if certificate == "__default__" else certificate,
        sp_entity_id=f"https://localhost/auth/sso/{organization_id}/metadata",
        sp_acs_url=f"http://localhost:8000/api/v1/auth/sso/{organization_id}/callback",
    )
    db_session.add(config)
    await db_session.commit()
    return config


def params_for_config(config: Any, email: str, **overrides: Any) -> SamlParams:
    """Valid response parameters for an organisation's configuration (IdP-initiated)."""
    values: dict[str, Any] = {
        "sp_entity_id": config.sp_entity_id,
        "acs_url": config.sp_acs_url,
        "idp_entity_id": config.idp_entity_id or TEST_IDP_ENTITY_ID,
        "name_id": email,
        "attributes": {"email": [email]},
    }
    values.update(overrides)
    return SamlParams(**values)


def signed_b64_for_config(
    config: Any,
    email: str,
    *,
    flavor: Flavor = "okta",
    target: SignTarget = "response",
    **overrides: Any,
) -> str:
    """A base64 ``SAMLResponse`` the configuration accepts (fresh assertion ID each call)."""
    return to_b64(
        signed_response(params_for_config(config, email, **overrides), flavor=flavor, target=target)
    )


__all__ = [
    "BEARER",
    "SAMLP_NS",
    "SAML_NS",
    "TEST_IDP_ENTITY_ID",
    "IdpKeys",
    "SamlParams",
    "assertion_of",
    "attributes_for",
    "build_assertion",
    "build_response",
    "ec_keys",
    "params_for_config",
    "rsa_keys",
    "seed_sso_config",
    "sign_element",
    "signed_b64_for_config",
    "signed_response",
    "to_b64",
    "to_bytes",
]
