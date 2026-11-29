from __future__ import annotations

import base64
import binascii
import urllib.error
import urllib.parse
import zlib
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4
from xml.sax.saxutils import escape as xml_escape

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.sso.services import saml_state
from app.domains.sso.services.saml_io import open_idp_url, parse_untrusted_xml
from app.domains.sso.services.saml_signature import SamlValidationError, load_certificates
from app.domains.sso.services.saml_validation import (
    MAX_RESPONSE_BYTES,
    SamlValidationContext,
    ValidatedAssertion,
    validate_saml_response,
)
from app.models.org_sso_config import OrgSSOConfig

_SAML_NS = "urn:oasis:names:tc:SAML:2.0:metadata"
_DS_NS = "http://www.w3.org/2000/09/xmldsig#"

_ATTR_ENTITIES = {'"': "&quot;"}
_MAX_METADATA_BYTES = 512 * 1024  # 512 KB
_FETCH_TIMEOUT_SECONDS = 8


def _sp_entity_id_for_org(organization_id: str) -> str:
    return f"{str(settings.api_base_url).rstrip('/')}/auth/sso/{organization_id}/metadata"


def _sp_acs_url_for_org(organization_id: str) -> str:
    return f"{str(settings.api_base_url).rstrip('/')}{settings.api_prefix}/auth/sso/{organization_id}/callback"


def _metadata_certificates(root: Any, ns: dict[str, str]) -> list[str]:
    """Signing certificates of the IdP descriptor as PEM blocks (several during rotation)."""
    descriptors = root.findall(".//md:IDPSSODescriptor/md:KeyDescriptor", ns)
    pems: list[str] = []
    for descriptor in descriptors:
        if descriptor.get("use") not in (None, "signing"):
            continue
        for cert_elem in descriptor.findall(".//ds:X509Certificate", ns):
            body = "".join("".join(cert_elem.itertext()).split())
            if body:
                pems.append(_pem(body))
    if not pems:
        cert_elem = root.find(f".//{{{_DS_NS}}}X509Certificate")
        if cert_elem is not None:
            body = "".join("".join(cert_elem.itertext()).split())
            if body:
                pems.append(_pem(body))
    return list(dict.fromkeys(pems))


def _pem(body: str) -> str:
    lines = [body[i : i + 64] for i in range(0, len(body), 64)]
    return "-----BEGIN CERTIFICATE-----\n" + "\n".join(lines) + "\n-----END CERTIFICATE-----"


def _parse_saml_metadata(xml_bytes: bytes) -> dict:
    """Extract SSO URL, entity ID, and signing certificates from IdP SAML metadata XML."""
    try:
        root = parse_untrusted_xml(xml_bytes)
    except ValueError as exc:
        raise ValueError(f"Invalid IdP metadata: {exc}") from exc

    entity_id: str | None = None
    sso_url: str | None = None
    if "EntityDescriptor" in root.tag:
        entity_id = root.get("entityID")

    ns = {"md": _SAML_NS, "ds": _DS_NS}
    sso_elem = root.find(".//md:IDPSSODescriptor/md:SingleSignOnService", ns)
    if sso_elem is None:
        sso_elem = root.find(f".//{{{_SAML_NS}}}SingleSignOnService")
    if sso_elem is not None:
        sso_url = sso_elem.get("Location")

    certificates = _metadata_certificates(root, ns)
    return {
        "entity_id": entity_id,
        "sso_url": sso_url,
        "certificate": "\n".join(certificates) if certificates else None,
    }


def _fetch_metadata_url(url: str) -> bytes:
    """Fetch IdP metadata XML from a URL. Raises ValueError on failure."""
    try:
        with open_idp_url(url, method="GET", timeout=_FETCH_TIMEOUT_SECONDS) as resp:
            content_bytes = resp.read(_MAX_METADATA_BYTES + 1)
    except ValueError:
        raise
    except urllib.error.URLError as exc:
        raise ValueError(f"Could not reach IdP metadata URL: {exc.reason}") from exc
    except Exception as exc:
        raise ValueError(f"Failed to fetch IdP metadata: {exc}") from exc

    if len(content_bytes) > _MAX_METADATA_BYTES:
        raise ValueError("IdP metadata response exceeds maximum allowed size")
    return content_bytes


def _build_authn_request(
    sp_entity_id: str, idp_sso_url: str, relay_state: str, *, acs_url: str
) -> tuple[str, str]:
    """Build a minimal SAML AuthnRequest; return ``(redirect_url, request_id)``.

    HTTP-Redirect binding: the XML is DEFLATE-compressed (raw, no zlib header), then base64
    and URL encoded, as the binding requires (0.9.0; before it was sent uncompressed). The ID
    is stored by the caller so the response can be correlated through ``InResponseTo``.
    """
    request_id = "_" + uuid4().hex
    issue_instant = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    authn_xml = (
        f"<samlp:AuthnRequest"
        f' xmlns:samlp="urn:oasis:names:tc:SAML:2.0:protocol"'
        f' xmlns:saml="urn:oasis:names:tc:SAML:2.0:assertion"'
        f' ID="{request_id}"'
        f' Version="2.0"'
        f' IssueInstant="{issue_instant}"'
        f' Destination="{xml_escape(idp_sso_url, _ATTR_ENTITIES)}"'
        f' AssertionConsumerServiceURL="{xml_escape(acs_url, _ATTR_ENTITIES)}"'
        f' ProtocolBinding="urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST">'
        f"<saml:Issuer>{xml_escape(sp_entity_id)}</saml:Issuer>"
        f"</samlp:AuthnRequest>"
    )
    compressor = zlib.compressobj(level=9, wbits=-15)
    deflated = compressor.compress(authn_xml.encode("utf-8")) + compressor.flush()
    encoded = base64.b64encode(deflated).decode("ascii")
    params = urllib.parse.urlencode({"SAMLRequest": encoded, "RelayState": relay_state})
    separator = "&" if "?" in idp_sso_url else "?"
    return f"{idp_sso_url}{separator}{params}", request_id


@dataclass(frozen=True)
class SsoIdentity:
    """The identity a validated SAML response asserts, read from the verified assertion."""

    name_id: str
    email: str
    display_name: str | None
    assertion_id: str
    sp_initiated: bool
    signed: bool


_EMAIL_ATTRIBUTES = (
    "email",
    "mail",
    "emailAddress",
    "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/emailaddress",
    "urn:oid:0.9.2342.19200300.100.1.3",
)
_NAME_ATTRIBUTES = (
    "displayName",
    "cn",
    "name",
    "http://schemas.microsoft.com/identity/claims/displayname",
    "urn:oid:2.16.840.1.113730.3.1.241",
)


def _resolve_identity(
    assertion: ValidatedAssertion, mapping: dict[str, Any]
) -> tuple[str, str | None]:
    email: str | None = None
    for candidate in (mapping.get("email", "email"), *_EMAIL_ATTRIBUTES):
        email = assertion.first_attribute(str(candidate))
        if email:
            break
    if not email:
        if "@" not in assertion.name_id:
            raise SamlValidationError("saml_email_missing")
        email = assertion.name_id
    display_name: str | None = None
    for candidate in (mapping.get("display_name", "displayName"), *_NAME_ATTRIBUTES):
        display_name = assertion.first_attribute(str(candidate))
        if display_name:
            break
    if not display_name:
        given = assertion.first_attribute(str(mapping.get("first_name", "firstName")))
        family = assertion.first_attribute(str(mapping.get("last_name", "lastName")))
        display_name = " ".join(part for part in (given, family) if part) or None
    return email.strip().lower(), display_name


class SSOService:
    async def get_config(self, db: AsyncSession, *, organization_id: UUID) -> OrgSSOConfig | None:
        result = await db.execute(
            select(OrgSSOConfig).where(OrgSSOConfig.organization_id == organization_id)
        )
        return result.scalar_one_or_none()

    async def get_config_by_domain(self, db: AsyncSession, *, domain: str) -> OrgSSOConfig | None:
        result = await db.execute(
            select(OrgSSOConfig).where(
                OrgSSOConfig.domain == domain.strip().lower(),
                OrgSSOConfig.enabled.is_(True),
            )
        )
        return result.scalar_one_or_none()

    async def get_config_by_org_id_str(
        self, db: AsyncSession, *, organization_id: str
    ) -> OrgSSOConfig | None:
        try:
            org_uuid = UUID(organization_id)
        except ValueError:
            return None
        return await self.get_config(db, organization_id=org_uuid)

    async def upsert_config(
        self,
        db: AsyncSession,
        *,
        organization_id: UUID,
        payload: dict,
        actor_id: UUID | None,
    ) -> OrgSSOConfig:
        existing = await self.get_config(db, organization_id=organization_id)
        org_id_str = str(organization_id)

        idp_metadata_xml: str | None = payload.get("idp_metadata_xml")
        idp_metadata_url: str | None = payload.get("idp_metadata_url")

        # Parse SAML metadata if provided
        idp_sso_url: str | None = payload.get("idp_sso_url")
        idp_entity_id: str | None = payload.get("idp_entity_id")
        idp_certificate: str | None = payload.get("idp_certificate")

        if idp_metadata_xml:
            try:
                parsed = _parse_saml_metadata(idp_metadata_xml.encode("utf-8"))
                idp_sso_url = idp_sso_url or parsed.get("sso_url")
                idp_entity_id = idp_entity_id or parsed.get("entity_id")
                idp_certificate = idp_certificate or parsed.get("certificate")
            except ValueError:
                pass

        if existing is None:
            config = OrgSSOConfig(
                organization_id=organization_id,
                sp_entity_id=_sp_entity_id_for_org(org_id_str),
                sp_acs_url=_sp_acs_url_for_org(org_id_str),
                created_by_id=actor_id,
            )
            db.add(config)
        else:
            config = existing

        config.sso_type = payload.get("sso_type", "saml")
        config.domain = payload["domain"].strip().lower()
        config.enabled = payload.get("enabled", False)
        config.idp_metadata_url = idp_metadata_url
        config.idp_metadata_xml = idp_metadata_xml
        config.idp_sso_url = idp_sso_url
        config.idp_entity_id = idp_entity_id
        # 0.9.0 (R09-10): the certificate is never returned to the client, so a save without
        # a new certificate (or metadata carrying one) keeps the stored certificate instead of
        # clearing it; deleting the configuration removes it.
        if idp_certificate:
            config.idp_certificate = idp_certificate
        config.attribute_mapping = payload.get("attribute_mapping") or {}
        config.updated_by_id = actor_id

        await db.flush()
        await db.refresh(config)
        return config

    async def delete_config(self, db: AsyncSession, *, organization_id: UUID) -> bool:
        config = await self.get_config(db, organization_id=organization_id)
        if config is None:
            return False
        await db.delete(config)
        await db.flush()
        return True

    async def test_connection(
        self,
        db: AsyncSession,
        *,
        organization_id: UUID,
        idp_metadata_url: str | None,
        idp_metadata_xml: str | None,
        idp_sso_url: str | None,
    ) -> dict:
        """Validate that the IdP configuration is reachable and parseable."""
        now = datetime.now(UTC)
        detail: str
        success: bool

        try:
            if idp_metadata_url:
                xml_bytes = _fetch_metadata_url(idp_metadata_url)
                _parse_saml_metadata(xml_bytes)
                detail = "IdP metadata URL is reachable and contains valid SAML metadata."
                success = True
            elif idp_metadata_xml:
                _parse_saml_metadata(idp_metadata_xml.encode("utf-8"))
                detail = "IdP metadata XML is valid and parseable."
                success = True
            elif idp_sso_url:
                # Minimal reachability: try a HEAD/GET to the SSO URL
                try:
                    open_idp_url(idp_sso_url, method="HEAD", timeout=_FETCH_TIMEOUT_SECONDS).close()
                    detail = "IdP SSO URL is reachable."
                    success = True
                except urllib.error.HTTPError as http_err:
                    # IdPs often return 302/400 for bare SSO URLs — still reachable
                    if http_err.code < 500:
                        detail = f"IdP SSO URL responded with HTTP {http_err.code} (reachable)."
                        success = True
                    else:
                        detail = f"IdP SSO URL returned server error: HTTP {http_err.code}."
                        success = False
            else:
                detail = "No IdP metadata URL, XML, or SSO URL provided. Nothing to test."
                success = False
        except ValueError as exc:
            detail = str(exc)
            success = False
        except Exception as exc:
            detail = f"Unexpected error during connection test: {exc}"
            success = False

        # Persist test result on config if it exists
        config = await self.get_config(db, organization_id=organization_id)
        if config is not None:
            config.last_test_at = now
            config.last_test_result = "success" if success else "failure"
            config.last_test_error = None if success else detail
            await db.flush()

        return {
            "success": success,
            "result": "success" if success else "failure",
            "detail": detail,
            "checked_at": now,
        }

    async def start_authn(
        self, db: AsyncSession, config: OrgSSOConfig, *, relay_state: str
    ) -> str | None:
        """Return the IdP redirect URL and store the request ID; ``None`` when incomplete."""
        if not config.idp_sso_url:
            return None
        url, request_id = _build_authn_request(
            config.sp_entity_id, config.idp_sso_url, relay_state, acs_url=config.sp_acs_url
        )
        await saml_state.remember_request(
            db, organization_id=config.organization_id, request_id=request_id
        )
        return url

    def validation_context(self, config: OrgSSOConfig, *, now: datetime) -> SamlValidationContext:
        """What the organisation's configuration expects; raises for an unreadable certificate."""
        return SamlValidationContext(
            sp_entity_id=config.sp_entity_id,
            sp_acs_url=config.sp_acs_url,
            idp_entity_id=config.idp_entity_id,
            certificates=load_certificates(config.idp_certificate),
            require_signature=settings.sso_saml_require_signature,
            allow_sha1=settings.sso_saml_allow_sha1,
            clock_skew_seconds=settings.sso_saml_clock_skew_seconds,
            now=now,
        )

    async def validate_callback(
        self,
        db: AsyncSession,
        *,
        saml_response_b64: str,
        config: OrgSSOConfig,
        now: datetime | None = None,
    ) -> SsoIdentity:
        """Validate a posted ``SAMLResponse`` fully; raise :class:`SamlValidationError`.

        Order: decode, structure, signature, issuer, destination, time window, audience,
        subject confirmation (all pure), then request correlation and replay (database).
        """
        checked_at = now or datetime.now(UTC)
        ctx = self.validation_context(config, now=checked_at)
        if len(saml_response_b64) > MAX_RESPONSE_BYTES * 2:
            raise SamlValidationError("saml_too_large")
        try:
            xml_bytes = base64.b64decode("".join(saml_response_b64.split()), validate=True)
        except (binascii.Error, ValueError) as exc:
            raise SamlValidationError("saml_malformed") from exc
        assertion = validate_saml_response(xml_bytes, ctx)
        email, display_name = _resolve_identity(assertion, config.attribute_mapping or {})
        sp_initiated = await saml_state.check_correlation(
            db, organization_id=config.organization_id, assertion=assertion
        )
        await saml_state.register_assertion(
            db, organization_id=config.organization_id, assertion=assertion, now=checked_at
        )
        return SsoIdentity(
            name_id=assertion.name_id,
            email=email,
            display_name=display_name,
            assertion_id=assertion.assertion_id,
            sp_initiated=sp_initiated,
            signed=assertion.signed,
        )
