from __future__ import annotations

import sys
from types import ModuleType, SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.scim.services import domain_verification_service as dvs
from app.domains.scim.services.domain_verification_service import DomainVerificationService
from app.models.organization import Organization

TOKEN = "a" * 48


def _install_fake_dns(monkeypatch: pytest.MonkeyPatch, records: list[list[bytes]]) -> list[tuple]:
    calls: list[tuple] = []
    resolver = ModuleType("dns.resolver")

    def resolve(host: str, kind: str, lifetime: int) -> list[SimpleNamespace]:
        calls.append((host, kind, lifetime))
        return [SimpleNamespace(strings=strings) for strings in records]

    resolver.resolve = resolve  # type: ignore[attr-defined]
    pkg = ModuleType("dns")
    pkg.resolver = resolver  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "dns", pkg)
    monkeypatch.setitem(sys.modules, "dns.resolver", resolver)
    return calls


def test_resolve_txt_with_dnspython(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _install_fake_dns(monkeypatch, [[b"hello", b"world"]])
    assert dvs._resolve_txt("_rudix-challenge.example.com") == ["hello", "world"]
    assert calls == [("_rudix-challenge.example.com", "TXT", 8)]


def test_resolve_txt_without_dnspython_raises_clear_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(sys.modules, "dns", None)
    monkeypatch.setitem(sys.modules, "dns.resolver", None)
    monkeypatch.setattr(dvs.socket, "getaddrinfo", lambda *a, **k: [])
    with pytest.raises(RuntimeError, match="dnspython is required"):
        dvs._resolve_txt("x.example.com")


def test_resolve_txt_swallows_gaierror(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "dns", None)
    monkeypatch.setitem(sys.modules, "dns.resolver", None)

    def gai(*a: object, **k: object) -> None:
        raise dvs.socket.gaierror("no")

    monkeypatch.setattr(dvs.socket, "getaddrinfo", gai)
    with pytest.raises(RuntimeError, match="dnspython is required"):
        dvs._resolve_txt("x.example.com")


def test_check_dns_txt_outcomes(monkeypatch: pytest.MonkeyPatch) -> None:
    expected = f"rudix-domain-verify={TOKEN}"
    monkeypatch.setattr(dvs, "_resolve_txt", lambda host: ["other", f"  {expected} "])
    ok, msg = dvs._check_dns_txt("example.com", TOKEN)
    assert ok is True and "verified" in msg

    monkeypatch.setattr(dvs, "_resolve_txt", lambda host: ["nope"])
    ok, msg = dvs._check_dns_txt("example.com", TOKEN)
    assert ok is False
    assert "did not match" in msg and "_rudix-challenge.example.com" in msg

    monkeypatch.setattr(dvs, "_resolve_txt", lambda host: [])
    ok, msg = dvs._check_dns_txt("example.com", TOKEN)
    assert (ok, msg) == (False, "No TXT records found at _rudix-challenge.example.com.")

    def boom(host: str) -> list[str]:
        raise RuntimeError("timeout")

    monkeypatch.setattr(dvs, "_resolve_txt", boom)
    ok, msg = dvs._check_dns_txt("example.com", TOKEN)
    assert ok is False and msg == "DNS lookup failed: timeout"


def test_generated_tokens_are_random_hex() -> None:
    a, b = dvs._generate_verification_token(), dvs._generate_verification_token()
    assert a != b and len(a) == 48
    int(a, 16)


async def _org(db: AsyncSession) -> Organization:
    org = Organization(name="DV Org", slug=f"dv-{uuid4().hex[:8]}")
    db.add(org)
    await db.flush()
    return org


@pytest.mark.asyncio
async def test_initiate_normalizes_domain_and_retry_resets_state(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc = DomainVerificationService()
    org = await _org(db_session)
    rec = await svc.initiate(
        db_session, organization_id=org.id, domain="  @Example.COM ", actor_id=None
    )
    assert rec.domain == "example.com" and rec.status == "pending"
    first_token = rec.verification_token

    monkeypatch.setattr(dvs, "_resolve_txt", lambda host: [f"rudix-domain-verify={first_token}"])
    checked = await svc.check(db_session, verification_id=rec.id, organization_id=str(org.id))
    assert checked.status == "verified" and checked.verified_at is not None
    assert checked.last_checked_at is not None

    again = await svc.initiate(
        db_session, organization_id=org.id, domain="example.com", actor_id=None
    )
    assert again.id == rec.id
    assert again.status == "pending"
    assert again.verified_at is None and again.last_checked_at is None
    assert again.verification_token != first_token


@pytest.mark.asyncio
async def test_check_failure_records_reason_and_missing_record(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc = DomainVerificationService()
    org = await _org(db_session)
    rec = await svc.initiate(db_session, organization_id=org.id, domain="acme.io", actor_id=None)
    monkeypatch.setattr(dvs, "_resolve_txt", lambda host: [])
    failed = await svc.check(db_session, verification_id=rec.id, organization_id=org.id)
    assert failed.status == "failed"
    assert failed.failure_reason == "No TXT records found at _rudix-challenge.acme.io."

    with pytest.raises(ValueError, match="not found"):
        await svc.check(db_session, verification_id=uuid4(), organization_id=org.id)


@pytest.mark.asyncio
async def test_list_get_delete_are_organization_scoped(db_session: AsyncSession) -> None:
    svc = DomainVerificationService()
    org_a, org_b = await _org(db_session), await _org(db_session)
    rec_a = await svc.initiate(db_session, organization_id=org_a.id, domain="a.com", actor_id=None)
    await svc.initiate(db_session, organization_id=org_a.id, domain="a2.com", actor_id=None)
    await svc.initiate(db_session, organization_id=org_b.id, domain="b.com", actor_id=org_b.id)

    listed = await svc.list_verifications(db_session, organization_id=org_a.id)
    assert {r.domain for r in listed} == {"a.com", "a2.com"}

    assert (
        await svc.get_verification(db_session, verification_id=rec_a.id, organization_id=org_b.id)
        is None
    )
    assert await svc.get_by_domain(db_session, domain=" A.com", organization_id=org_b.id) is None
    assert (
        await svc.get_by_domain(db_session, domain=" A.com", organization_id=org_a.id)
    ) is not None

    assert await svc.delete(db_session, verification_id=rec_a.id, organization_id=org_b.id) is False
    assert await svc.delete(db_session, verification_id=rec_a.id, organization_id=org_a.id) is True
    assert (
        await svc.get_verification(db_session, verification_id=rec_a.id, organization_id=org_a.id)
        is None
    )
