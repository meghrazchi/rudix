from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.email.providers.base import AbstractEmailProvider, EmailMessage, SendResult
from app.domains.public_contact import service as svc_module
from app.domains.public_contact.schemas import PublicContactSubmissionRequest
from app.domains.public_contact.service import PublicContactService


class FakeProvider(AbstractEmailProvider):
    def __init__(self, result: SendResult) -> None:
        self.result = result
        self.sent: list[EmailMessage] = []

    async def send(self, message: EmailMessage) -> SendResult:
        self.sent.append(message)
        return self.result

    @property
    def provider_name(self) -> str:
        return "fake"


def payload(**kw: Any) -> PublicContactSubmissionRequest:
    data: dict[str, Any] = {
        "full_name": "Alex Rivera",
        "work_email": "Alex@Example.com",
        "company": "Acme Legal",
        "role_title": "Head",
        "use_case": "Legal Q&A",
        "team_size": "51-250",
        "message": "We want a demo of citations.",
        "consent_accepted": True,
    }
    data.update(kw)
    return PublicContactSubmissionRequest(**data)


async def submit(
    db: AsyncSession, factory: Any, monkeypatch: pytest.MonkeyPatch, **settings_kw: Any
) -> Any:
    monkeypatch.setattr(settings, "contact_receiver_email", settings_kw.get("receiver", "Ops@X.io"))
    monkeypatch.setattr(settings, "email_enabled", settings_kw.get("enabled", True))
    return await PublicContactService(provider_factory=factory).submit(
        db,
        payload=payload(),
        request_id="req-1",
        ip_address="203.0.113.9",
        user_agent="agent" * 200,
    )


def test_schema_normalises_email_and_team_size() -> None:
    req = payload(work_email="MiXed@Example.COM", team_size="weird")
    assert req.work_email == "mixed@example.com"
    assert req.team_size == "custom"
    assert payload(team_size="11-50").team_size == "11-50"
    with pytest.raises(ValidationError, match="valid email"):
        payload(work_email="not-an-email")
    with pytest.raises(ValidationError, match="consent_accepted must be true"):
        payload(consent_accepted=False)


@pytest.mark.asyncio
async def test_receiver_not_configured_skips_email(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    def never() -> AbstractEmailProvider:
        raise AssertionError("provider must not be built")

    outcome = await submit(db_session, never, monkeypatch, receiver="   ")
    assert outcome.sent is False and outcome.failure_reason == "not_configured"
    sub = outcome.submission
    assert sub.email_status == "skipped"
    assert sub.email_error == "contact_receiver_email_not_configured"
    assert sub.receiver_email is None
    assert sub.work_email == "alex@example.com"
    assert len(sub.user_agent or "") == 512


@pytest.mark.asyncio
async def test_email_disabled_skips_email(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    outcome = await submit(db_session, lambda: FakeProvider(SendResult(True)), monkeypatch,
                           enabled=False)  # fmt: skip
    assert outcome.failure_reason == "not_configured" and outcome.sent is False
    assert outcome.submission.email_status == "skipped"
    assert outcome.submission.email_error == "email_disabled"
    assert outcome.submission.receiver_email == "ops@x.io"


@pytest.mark.asyncio
async def test_provider_configuration_error_is_recorded(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken() -> AbstractEmailProvider:
        raise ValueError("missing api key")

    outcome = await submit(db_session, broken, monkeypatch)
    assert outcome.sent is False and outcome.failure_reason == "send_failed"
    assert outcome.submission.email_status == "failed"
    assert outcome.submission.email_error == "ValueError"


@pytest.mark.asyncio
async def test_send_success_and_failure(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    ok = FakeProvider(SendResult(True, provider_message_id="m-1"))
    sent = await submit(db_session, lambda: ok, monkeypatch)
    assert sent.sent is True and sent.failure_reason is None
    assert sent.submission.email_status == "sent"
    assert sent.submission.provider_message_id == "m-1"
    assert sent.submission.email_provider == "fake"
    message = ok.sent[0]
    assert message.to_address == "ops@x.io" and message.reply_to == "alex@example.com"
    assert message.subject == "Rudix contact request from Acme Legal"
    assert message.headers == {"X-Rudix-Contact-Submission-ID": str(sent.submission.id)}
    assert message.text_body is not None
    assert "Request ID: req-1" in message.text_body
    assert "Acme Legal" in message.html_body

    failing = FakeProvider(SendResult(False, error_detail="x" * 3000))
    failed = await submit(db_session, lambda: failing, monkeypatch)
    assert failed.sent is False and failed.failure_reason == "send_failed"
    assert failed.submission.email_status == "failed"
    assert failed.submission.email_error == "x" * 2000

    blank = FakeProvider(SendResult(False))
    undetailed = await submit(db_session, lambda: blank, monkeypatch)
    assert undetailed.submission.email_error == "provider_send_failed"


def test_text_body_without_request_id() -> None:
    assert "Request ID: n/a" in svc_module._text_body(payload(), request_id=None)
    assert svc_module._normalize_receiver(None) is None
    assert svc_module._truncate(None, 5) is None
