from __future__ import annotations

import base64
import urllib.error
import zlib
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.sso.services import sso_service as mod
from app.domains.sso.services.saml_signature import SamlValidationError
from app.domains.sso.services.saml_validation import MAX_RESPONSE_BYTES, ValidatedAssertion
from app.domains.sso.services.sso_service import SSOService
from app.models.org_sso_config import OrgSSOConfig
from app.models.organization import Organization
from tests.saml_support import seed_sso_config, signed_b64_for_config

svc = SSOService()

METADATA = """<?xml version="1.0"?>
<md:EntityDescriptor xmlns:md="urn:oasis:names:tc:SAML:2.0:metadata"
    xmlns:ds="http://www.w3.org/2000/09/xmldsig#" entityID="https://idp.example.com/entity">
  <md:IDPSSODescriptor>
    <md:KeyDescriptor><ds:KeyInfo><ds:X509Data>
      <ds:X509Certificate>  MIICERT  </ds:X509Certificate>
    </ds:X509Data></ds:KeyInfo></md:KeyDescriptor>
    <md:SingleSignOnService Location="https://idp.example.com/sso"/>
  </md:IDPSSODescriptor>
</md:EntityDescriptor>"""

CERT_PEM = "-----BEGIN CERTIFICATE-----\nMIICERT\n-----END CERTIFICATE-----"


def _assertion(name_id: str, attrs: dict[str, str]) -> ValidatedAssertion:
    return ValidatedAssertion(
        name_id=name_id,
        assertion_id="_a1",
        issuer="https://idp.example.com",
        in_response_to=None,
        not_on_or_after=datetime.now(UTC) + timedelta(minutes=5),
        signed=True,
        attributes={key: [value] for key, value in attrs.items()},
    )


class _Resp:
    def __init__(self, body: bytes = b"") -> None:
        self._body = body
        self.closed = False

    def __enter__(self) -> _Resp:
        return self

    def __exit__(self, *a: Any) -> None:
        return None

    def read(self, n: int = -1) -> bytes:
        return self._body[:n] if n >= 0 else self._body

    def close(self) -> None:
        self.closed = True


def _patch_open(monkeypatch: pytest.MonkeyPatch, result: Any) -> list[tuple[str, str]]:
    calls: list[tuple[str, str]] = []

    def fake(url: str, *, method: str, timeout: float) -> _Resp:
        calls.append((url, method))
        if isinstance(result, BaseException):
            raise result
        return result

    monkeypatch.setattr(mod, "open_idp_url", fake)
    return calls


# ------------------------------------------------------------------ metadata parsing


def test_parse_saml_metadata_extracts_fields_and_rejects_bad_xml() -> None:
    parsed = mod._parse_saml_metadata(METADATA.encode())
    assert parsed == {
        "entity_id": "https://idp.example.com/entity",
        "sso_url": "https://idp.example.com/sso",
        "certificate": CERT_PEM,
    }
    with pytest.raises(ValueError, match="Invalid IdP metadata"):
        mod._parse_saml_metadata(b"<broken")
    bare = mod._parse_saml_metadata(b'<root xmlns="urn:x"/>')
    assert bare == {"entity_id": None, "sso_url": None, "certificate": None}


def test_fetch_metadata_url_error_mapping(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_open(monkeypatch, _Resp(b"<a/>"))
    assert mod._fetch_metadata_url("https://idp/m") == b"<a/>"

    _patch_open(monkeypatch, _Resp(b"x" * (mod._MAX_METADATA_BYTES + 5)))
    with pytest.raises(ValueError, match="exceeds maximum"):
        mod._fetch_metadata_url("https://idp/m")

    _patch_open(monkeypatch, ValueError("blocked host"))
    with pytest.raises(ValueError, match="blocked host"):
        mod._fetch_metadata_url("https://idp/m")

    _patch_open(monkeypatch, urllib.error.URLError("dns down"))
    with pytest.raises(ValueError, match="Could not reach IdP metadata URL: dns down"):
        mod._fetch_metadata_url("https://idp/m")

    _patch_open(monkeypatch, RuntimeError("weird"))
    with pytest.raises(ValueError, match="Failed to fetch IdP metadata: weird"):
        mod._fetch_metadata_url("https://idp/m")


# ------------------------------------------------------------------ authn + callback


def test_build_authn_request_is_deflated_and_correlatable() -> None:
    url, request_id = mod._build_authn_request(
        "https://sp/e", "https://idp/sso?tenant=1", "rs 1", acs_url="https://sp/acs?a=1&b=2"
    )
    parts = urlsplit(url)
    assert f"{parts.scheme}://{parts.netloc}{parts.path}" == "https://idp/sso"
    query = parse_qs(parts.query)
    assert query["tenant"] == ["1"]  # an existing query string is kept
    assert query["RelayState"] == ["rs 1"]
    xml = zlib.decompress(base64.b64decode(query["SAMLRequest"][0]), wbits=-15).decode()
    assert "<saml:Issuer>https://sp/e</saml:Issuer>" in xml
    assert f'ID="{request_id}"' in xml and request_id.startswith("_")
    assert 'AssertionConsumerServiceURL="https://sp/acs?a=1&amp;b=2"' in xml


@pytest.mark.asyncio
async def test_start_authn_without_sso_url_returns_none(db_session: AsyncSession) -> None:
    cfg = OrgSSOConfig(organization_id=uuid4(), sp_entity_id="x", sp_acs_url="y")
    assert await svc.start_authn(db_session, cfg, relay_state="r") is None


def test_resolve_identity_uses_mapping_then_fallbacks() -> None:
    email, name = mod._resolve_identity(
        _assertion("nameid-1", {"corpMail": " Alice@Example.COM ", "fullName": "Alice A"}),
        {"email": "corpMail", "display_name": "fullName"},
    )
    assert (email, name) == ("alice@example.com", "Alice A")

    # no email attribute: an email-shaped NameID is used; ``cn`` is a known name attribute
    assert mod._resolve_identity(_assertion("bob@example.com", {"cn": "Bob"}), {}) == (
        "bob@example.com",
        "Bob",
    )
    # default attribute names, and first/last name when no display name is asserted
    assert mod._resolve_identity(
        _assertion("n", {"mail": "c@example.com", "firstName": "C", "lastName": "D"}), {}
    ) == ("c@example.com", "C D")
    assert mod._resolve_identity(_assertion("n", {"mail": "c@example.com"}), {}) == (
        "c@example.com",
        None,
    )
    with pytest.raises(SamlValidationError) as exc:
        mod._resolve_identity(_assertion("opaque-id", {}), {})
    assert exc.value.code == "saml_email_missing"


@pytest.mark.asyncio
async def test_validate_callback_accepts_signed_response_with_mapping(
    db_session: AsyncSession,
) -> None:
    org = await _org(db_session)
    cfg = await seed_sso_config(db_session, org.id)
    cfg.attribute_mapping = {"email": "corpMail", "display_name": "fullName"}
    saml_b64 = signed_b64_for_config(
        cfg,
        "nameid-1",
        attributes={"corpMail": ["Alice@Example.COM"], "fullName": ["Alice A"]},
    )
    identity = await svc.validate_callback(db_session, saml_response_b64=saml_b64, config=cfg)
    assert identity.email == "alice@example.com" and identity.display_name == "Alice A"
    assert identity.name_id == "nameid-1"
    assert identity.signed is True and identity.sp_initiated is False


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("payload", "code"),
    [
        ("abc", "saml_malformed"),
        ("A" * (MAX_RESPONSE_BYTES * 2 + 1), "saml_too_large"),
        (base64.b64encode(b"<not xml").decode(), "saml_malformed"),
        (base64.b64encode(b'<r xmlns="urn:x"/>').decode(), "saml_not_a_response"),
    ],
)
async def test_validate_callback_rejections(
    db_session: AsyncSession, payload: str, code: str
) -> None:
    org = await _org(db_session)
    cfg = await seed_sso_config(db_session, org.id)
    with pytest.raises(SamlValidationError) as exc:
        await svc.validate_callback(db_session, saml_response_b64=payload, config=cfg)
    assert exc.value.code == code


# ------------------------------------------------------------------ test_connection


async def _org(db: AsyncSession) -> Organization:
    org = Organization(name="SSO", slug=f"sso-{uuid4().hex[:8]}")
    db.add(org)
    await db.flush()
    return org


@pytest.mark.asyncio
async def test_connection_variants_and_persistence(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org = await _org(db_session)
    kw: dict[str, Any] = {"organization_id": org.id}

    none = await svc.test_connection(
        db_session, idp_metadata_url=None, idp_metadata_xml=None, idp_sso_url=None, **kw
    )
    assert none["success"] is False and "Nothing to test" in none["detail"]

    cfg = await svc.upsert_config(
        db_session,
        organization_id=org.id,
        payload={"domain": "Example.com"},
        actor_id=None,
    )
    xml_ok = await svc.test_connection(
        db_session, idp_metadata_url=None, idp_metadata_xml=METADATA, idp_sso_url=None, **kw
    )
    assert xml_ok["success"] is True and xml_ok["result"] == "success"
    assert cfg.last_test_result == "success" and cfg.last_test_error is None

    xml_bad = await svc.test_connection(
        db_session, idp_metadata_url=None, idp_metadata_xml="<broken", idp_sso_url=None, **kw
    )
    assert xml_bad["success"] is False and "Invalid IdP metadata" in xml_bad["detail"]
    assert cfg.last_test_result == "failure" and "Invalid IdP metadata" in (
        cfg.last_test_error or ""
    )

    _patch_open(monkeypatch, _Resp(METADATA.encode()))
    url_ok = await svc.test_connection(
        db_session, idp_metadata_url="https://idp/m", idp_metadata_xml=None, idp_sso_url=None, **kw
    )
    assert url_ok["success"] is True and "reachable" in url_ok["detail"]

    _patch_open(monkeypatch, ValueError("private address blocked"))
    url_bad = await svc.test_connection(
        db_session, idp_metadata_url="https://idp/m", idp_metadata_xml=None, idp_sso_url=None, **kw
    )
    assert url_bad["success"] is False and url_bad["detail"] == "private address blocked"


@pytest.mark.asyncio
async def test_connection_sso_url_probe_outcomes(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org = await _org(db_session)

    async def probe() -> dict[str, Any]:
        return await svc.test_connection(
            db_session,
            organization_id=org.id,
            idp_metadata_url=None,
            idp_metadata_xml=None,
            idp_sso_url="https://idp/sso",
        )

    resp = _Resp()
    calls = _patch_open(monkeypatch, resp)
    ok = await probe()
    assert ok["success"] is True and calls == [("https://idp/sso", "HEAD")] and resp.closed

    def http_error(code: int) -> urllib.error.HTTPError:
        return urllib.error.HTTPError("https://idp/sso", code, "x", {}, None)  # type: ignore[arg-type]

    _patch_open(monkeypatch, http_error(302))
    redirect = await probe()
    assert redirect["success"] is True and "HTTP 302" in redirect["detail"]

    _patch_open(monkeypatch, http_error(503))
    down = await probe()
    assert down["success"] is False and "HTTP 503" in down["detail"]

    _patch_open(monkeypatch, RuntimeError("kaboom"))
    boom = await probe()
    assert boom["success"] is False and "Unexpected error" in boom["detail"]


# ------------------------------------------------------------------ config CRUD


@pytest.mark.asyncio
async def test_upsert_parses_metadata_and_respects_explicit_values(
    db_session: AsyncSession,
) -> None:
    org = await _org(db_session)
    cfg = await svc.upsert_config(
        db_session,
        organization_id=org.id,
        payload={
            "domain": "  ACME.io ",
            "enabled": True,
            "idp_metadata_xml": METADATA,
            "idp_entity_id": "explicit-entity",
            "attribute_mapping": {"email": "mail"},
        },
        actor_id=None,
    )
    assert cfg.domain == "acme.io" and cfg.enabled is True
    assert cfg.idp_sso_url == "https://idp.example.com/sso"
    assert cfg.idp_certificate == CERT_PEM
    assert cfg.idp_entity_id == "explicit-entity"
    assert cfg.sp_entity_id.endswith(f"/auth/sso/{org.id}/metadata")
    assert cfg.sp_acs_url.endswith(f"/auth/sso/{org.id}/callback")

    updated = await svc.upsert_config(
        db_session,
        organization_id=org.id,
        payload={"domain": "acme.io", "idp_metadata_xml": "<broken"},
        actor_id=None,
    )
    assert updated.id == cfg.id and updated.enabled is False
    assert updated.attribute_mapping == {}
    # a save without a new certificate keeps the stored one (it is never sent to clients)
    assert updated.idp_certificate == CERT_PEM


@pytest.mark.asyncio
async def test_lookup_by_domain_and_org_string_and_delete(db_session: AsyncSession) -> None:
    org, other = await _org(db_session), await _org(db_session)
    await svc.upsert_config(
        db_session,
        organization_id=org.id,
        payload={"domain": "a.io", "enabled": True},
        actor_id=None,
    )
    await svc.upsert_config(
        db_session, organization_id=other.id, payload={"domain": "b.io"}, actor_id=None
    )
    assert (await svc.get_config_by_domain(db_session, domain=" A.IO ")) is not None
    assert await svc.get_config_by_domain(db_session, domain="b.io") is None  # not enabled
    found = await svc.get_config_by_org_id_str(db_session, organization_id=str(org.id))
    assert found is not None and found.organization_id == org.id
    assert await svc.get_config_by_org_id_str(db_session, organization_id="not-a-uuid") is None

    assert await svc.delete_config(db_session, organization_id=org.id) is True
    assert await svc.delete_config(db_session, organization_id=org.id) is False
    assert await svc.get_config(db_session, organization_id=other.id) is not None
