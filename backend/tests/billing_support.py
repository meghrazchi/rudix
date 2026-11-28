"""Shared fakes and fixtures for the payment tests (0.9.0, B1, R09-03).

``FakeStripe`` is an in-memory Stripe served through ``httpx.MockTransport``: no network,
no real keys. Object shapes come from the hand-written fixtures in ``fixtures/stripe``.
"""

from __future__ import annotations

import copy
import json
import time
from collections.abc import AsyncIterator, Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl
from uuid import UUID, uuid4

import httpx
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.factory import get_auth_provider
from app.auth.token_codec import create_app_access_token
from app.core.config import AuthProvider, settings
from app.db.session import get_db_session
from app.domains.billing.providers.factory import set_payment_provider_override
from app.domains.billing.providers.stripe.adapter import build_stripe_provider
from app.domains.billing.providers.stripe.webhook_signature import build_signature_header
from app.domains.billing.repositories.billing import BillingRepository
from app.domains.billing.services import plan_catalog
from app.main import app
from app.models.enums import OrganizationRole
from app.models.organization import Organization
from app.models.organization_member import OrganizationMember
from app.models.user import User

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "stripe"
SECRET_KEY = "sk_test_placeholder_not_a_key"
WEBHOOK_SECRET = "whsec_test_current_placeholder"
PREVIOUS_SECRET = "whsec_test_previous_placeholder"
PROVIDER_ERROR_BODY = "internal provider detail cus_secret_marker"

TEAM_LIMITS = {
    "seats": {"soft_limit": 20, "hard_limit": 25, "reset_window": "none"},
    "questions": {"soft_limit": 2000, "hard_limit": 2500, "reset_window": "per_day"},
}
BUSINESS_LIMITS = {
    "seats": {"soft_limit": 90, "hard_limit": 100, "reset_window": "none"},
    "questions": {"soft_limit": 10000, "hard_limit": 12000, "reset_window": "per_day"},
}
FREE_LIMITS = {"seats": {"soft_limit": 2, "hard_limit": 3, "reset_window": "none"}}
PRICE_INTERVALS = {
    "price_team_month": "month",
    "price_team_year": "year",
    "price_business_month": "month",
}


def load_fixture(name: str, organization_id: str | UUID = "") -> dict[str, Any]:
    text = (FIXTURES / f"{name}.json").read_text()
    return json.loads(text.replace("{{organization_id}}", str(organization_id)))


def make_event(
    event_type: str, obj: dict[str, Any], *, event_id: str | None = None, created: int
) -> dict[str, Any]:
    return {
        "id": event_id or f"evt_{uuid4().hex[:20]}",
        "object": "event",
        "api_version": "2024-06-20",
        "created": created,
        "data": {"object": obj},
        "livemode": False,
        "pending_webhooks": 1,
        "type": event_type,
    }


def signed(
    event: dict[str, Any], *, secret: str = WEBHOOK_SECRET, timestamp: int | None = None
) -> tuple[bytes, dict[str, str]]:
    body = json.dumps(event).encode()
    ts = int(time.time()) if timestamp is None else timestamp
    return body, {
        "Stripe-Signature": build_signature_header(secret, ts, body),
        "Content-Type": "application/json",
    }


@dataclass
class RecordedRequest:
    method: str
    path: str
    headers: dict[str, str]
    form: dict[str, str]


class FakeStripe:
    """Just enough of Stripe's API for the adapter, with request recording and fault
    injection (``fail_next`` statuses are answered in order before normal handling)."""

    def __init__(self) -> None:
        self.requests: list[RecordedRequest] = []
        self.customers: dict[str, dict[str, Any]] = {}
        self.subscriptions: dict[str, dict[str, Any]] = {}
        self.invoices: list[dict[str, Any]] = []
        self.fail_next: list[int] = []
        self.date_header: str | None = None
        self._idempotent: dict[str, tuple[int, bytes]] = {}
        self._counter = 0
        # Called with each request before it is answered (tests observe caller state).
        self.on_request: Callable[[httpx.Request], None] | None = None

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def calls(self, method: str, path_prefix: str) -> list[RecordedRequest]:
        return [r for r in self.requests if r.method == method and r.path.startswith(path_prefix)]

    def add_subscription(self, sub: dict[str, Any]) -> dict[str, Any]:
        self.subscriptions[sub["id"]] = sub
        return sub

    def _next(self, prefix: str) -> str:
        self._counter += 1
        return f"{prefix}_fake{self._counter}"

    def _respond(self, payload: dict[str, Any], status: int = 200) -> httpx.Response:
        headers = {"Date": self.date_header} if self.date_header else {}
        return httpx.Response(status, json=payload, headers=headers)

    def handle(self, request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            form = dict(request.url.params.multi_items())
        else:
            form = dict(parse_qsl(request.content.decode()))
        self.requests.append(
            RecordedRequest(request.method, request.url.path, dict(request.headers), form)
        )
        if self.on_request is not None:
            self.on_request(request)
        if self.fail_next:
            status = self.fail_next.pop(0)
            return httpx.Response(status, json={"error": {"message": PROVIDER_ERROR_BODY}})
        key = request.headers.get("idempotency-key")
        if key and key in self._idempotent:
            status, content = self._idempotent[key]
            return httpx.Response(status, content=content)
        response = self._route(request.method, request.url.path, form)
        if key:
            self._idempotent[key] = (response.status_code, response.read())
        return response

    def _route(self, method: str, path: str, form: dict[str, str]) -> httpx.Response:
        parts = path.strip("/").split("/")[1:]
        if parts == ["customers"] and method == "POST":
            customer = {
                "id": self._next("cus"),
                "object": "customer",
                "name": form.get("name"),
                "email": form.get("email"),
                "address": None,
                "metadata": {"organization_id": form.get("metadata[organization_id]")},
            }
            self.customers[customer["id"]] = customer
            return self._respond(customer)
        if len(parts) == 2 and parts[0] == "customers":
            customer = self.customers.get(parts[1])
            if customer is None:
                return httpx.Response(404, json={"error": {"message": PROVIDER_ERROR_BODY}})
            if method == "POST":
                self._update_customer(customer, form)
            return self._respond(customer)
        if parts == ["checkout", "sessions"]:
            session_id = self._next("cs_test")
            return self._respond(
                {
                    "id": session_id,
                    "object": "checkout.session",
                    "mode": form.get("mode"),
                    "customer": form.get("customer"),
                    "url": f"https://checkout.stripe.com/c/pay/{session_id}",
                }
            )
        if parts == ["billing_portal", "sessions"]:
            return self._respond(
                {
                    "id": self._next("bps"),
                    "object": "billing_portal.session",
                    "customer": form.get("customer"),
                    "return_url": form.get("return_url"),
                    "url": "https://billing.stripe.com/p/session/test_fake",
                }
            )
        if parts == ["invoices", "upcoming"]:
            return self._respond(load_fixture("upcoming_invoice"))
        if parts == ["invoices"]:
            return self._respond({"object": "list", "data": self.invoices, "has_more": False})
        if len(parts) == 2 and parts[0] == "subscriptions":
            return self._subscription(method, parts[1], form)
        return httpx.Response(404, json={"error": {"message": PROVIDER_ERROR_BODY}})

    def _update_customer(self, customer: dict[str, Any], form: dict[str, str]) -> None:
        for field in ("name", "email"):
            if field in form:
                customer[field] = form[field]
        address = dict(customer.get("address") or {})
        for key, value in form.items():
            if key.startswith("address["):
                address[key[len("address[") : -1]] = value
        customer["address"] = address or None

    def _subscription(self, method: str, sub_id: str, form: dict[str, str]) -> httpx.Response:
        sub = self.subscriptions.get(sub_id)
        if sub is None:
            return httpx.Response(404, json={"error": {"message": PROVIDER_ERROR_BODY}})
        if method == "POST":
            if "items[0][price]" in form:
                price = sub["items"]["data"][0]["price"]
                price["id"] = form["items[0][price]"]
                price["recurring"]["interval"] = PRICE_INTERVALS.get(price["id"], "month")
            if "cancel_at_period_end" in form:
                sub["cancel_at_period_end"] = form["cancel_at_period_end"] == "true"
        elif method == "DELETE":
            sub["status"] = "canceled"
        return self._respond(copy.deepcopy(sub))


def stripe_subscription(
    organization_id: str | UUID,
    *,
    sub_id: str = "sub_1PfakeSubscription",
    customer: str = "cus_PfakeCustomer",
    status: str = "active",
    price: str = "price_team_month",
) -> dict[str, Any]:
    sub = load_fixture("subscription", organization_id)
    sub["id"] = sub_id
    sub["customer"] = customer
    sub["status"] = status
    item_price = sub["items"]["data"][0]["price"]
    item_price["id"] = price
    item_price["recurring"]["interval"] = PRICE_INTERVALS.get(price, "month")
    return sub


def stripe_invoice(
    organization_id: str | UUID,
    *,
    invoice_id: str = "in_PfakeInvoice",
    customer: str = "cus_PfakeCustomer",
    subscription: str = "sub_1PfakeSubscription",
    status: str = "paid",
) -> dict[str, Any]:
    invoice = load_fixture("invoice", organization_id)
    invoice.update({"id": invoice_id, "customer": customer, "subscription": subscription})
    invoice["status"] = status
    if status != "paid":
        invoice["amount_paid"] = 0
    return invoice


async def seed_plans(session: AsyncSession) -> None:
    repo = BillingRepository()
    for values in (
        {
            "plan_key": "team",
            "display_name": "Team",
            "sort_order": 10,
            "quota_limits": TEAM_LIMITS,
            "stage_limits": None,
            "provider_prices": {"stripe": {"month": "price_team_month", "year": "price_team_year"}},
            "display_prices": {"month": {"amount_minor": 4900, "currency": "usd"}},
        },
        {
            "plan_key": "business",
            "display_name": "Business",
            "sort_order": 20,
            "quota_limits": BUSINESS_LIMITS,
            "stage_limits": {"graph_rag": True},
            "provider_prices": {"stripe": {"month": "price_business_month"}},
            "display_prices": {"month": {"amount_minor": 19900, "currency": "usd"}},
        },
        {
            "plan_key": "free",
            "display_name": "Free",
            "is_active": False,
            "quota_limits": FREE_LIMITS,
            "stage_limits": None,
            "provider_prices": {},
            "display_prices": {},
        },
    ):
        await repo.upsert_plan(session, values)
    await session.commit()
    plan_catalog.invalidate_cache()


async def seed_org_user(
    session: AsyncSession, *, role: OrganizationRole = OrganizationRole.owner
) -> tuple[Organization, User]:
    suffix = uuid4().hex[:8]
    organization = Organization(name=f"Billing {suffix}", slug=f"billing-{suffix}")
    session.add(organization)
    await session.flush()
    user = User(
        organization_id=organization.id,
        external_auth_id=f"billing-user-{suffix}",
        email=f"billing-{suffix}@example.com",
        display_name="Billing User",
    )
    session.add(user)
    await session.flush()
    session.add(
        OrganizationMember(organization_id=organization.id, user_id=user.id, role=role.value)
    )
    await session.commit()
    return organization, user


async def add_member(
    session: AsyncSession, organization: Organization, *, role: OrganizationRole
) -> User:
    suffix = uuid4().hex[:8]
    user = User(
        organization_id=organization.id,
        external_auth_id=f"billing-member-{suffix}",
        email=f"member-{suffix}@example.com",
        display_name="Member",
    )
    session.add(user)
    await session.flush()
    session.add(
        OrganizationMember(organization_id=organization.id, user_id=user.id, role=role.value)
    )
    await session.commit()
    return user


def auth_headers(user: User, organization: Organization) -> dict[str, str]:
    token = create_app_access_token(
        subject=user.external_auth_id,
        organization_id=str(organization.id),
        expires_in_seconds=600,
    )
    return {"Authorization": f"Bearer {token}"}


def configure_stripe(monkeypatch: pytest.MonkeyPatch, fake: FakeStripe) -> None:
    monkeypatch.setattr(settings, "billing_provider", "stripe")
    monkeypatch.setattr(settings, "stripe_secret_key", SecretStr(SECRET_KEY))
    monkeypatch.setattr(settings, "stripe_webhook_secret", SecretStr(WEBHOOK_SECRET))
    monkeypatch.setattr(settings, "stripe_webhook_secret_previous", None)
    set_payment_provider_override(
        build_stripe_provider(
            secret_key=SECRET_KEY,
            webhook_secrets=(WEBHOOK_SECRET, PREVIOUS_SECRET),
            api_base="https://api.stripe.test",
            api_version=settings.stripe_api_version,
            timeout_seconds=5,
            webhook_tolerance_seconds=settings.billing_webhook_tolerance_seconds,
            proration_behavior=settings.billing_proration_behavior,
            transport=fake.transport(),
            retry_wait_seconds=0,
        )
    )


@pytest.fixture
def fake_stripe(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeStripe]:
    fake = FakeStripe()
    monkeypatch.setattr(settings, "metrics_enabled", True)
    configure_stripe(monkeypatch, fake)
    plan_catalog.invalidate_cache()
    yield fake
    set_payment_provider_override(None)
    plan_catalog.invalidate_cache()


@pytest_asyncio.fixture
async def api_client(
    monkeypatch: pytest.MonkeyPatch, db_session: AsyncSession
) -> AsyncIterator[AsyncClient]:
    monkeypatch.setattr(settings, "auth_provider", AuthProvider.app)
    monkeypatch.setattr(settings, "app_auth_secret", SecretStr("test-secret"))
    monkeypatch.setattr(settings, "app_auth_issuer", "rudix-test")
    monkeypatch.setattr(settings, "app_auth_audience", "rudix-test-audience")
    monkeypatch.setattr(settings, "rate_limit_enabled", False)
    get_auth_provider.cache_clear()
    plan_catalog.invalidate_cache()

    async def _override() -> AsyncIterator[AsyncSession]:
        yield db_session

    app.dependency_overrides[get_db_session] = _override
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as c:
        yield c
    app.dependency_overrides.clear()
    get_auth_provider.cache_clear()
    plan_catalog.invalidate_cache()
