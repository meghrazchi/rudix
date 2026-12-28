"""Coverage round 2: email providers and OpenAI-compatible adapters."""

from __future__ import annotations

import os
import smtplib
import ssl
from types import SimpleNamespace
from typing import Any, ClassVar

import httpx
import pytest

os.environ.setdefault("ENVIRONMENT", "test")
os.environ.setdefault("API_BASE_URL", "http://localhost:8000")
os.environ.setdefault("FRONTEND_BASE_URL", "http://localhost:3000")
os.environ.setdefault(
    "DATABASE_URL", "postgresql+asyncpg://postgres:postgres@localhost:5432/rag_app"
)
os.environ.setdefault("QDRANT_URL", "http://localhost:6333")
os.environ.setdefault("QDRANT_COLLECTION", "documents")
os.environ.setdefault("OBJECT_STORAGE_ENDPOINT", "http://localhost:9000")
os.environ.setdefault("OBJECT_STORAGE_ACCESS_KEY", "storageadmin")
os.environ.setdefault("OBJECT_STORAGE_SECRET_KEY", "storageadmin")
os.environ.setdefault("OBJECT_STORAGE_BUCKET", "documents")
os.environ.setdefault("RABBITMQ_URL", "amqp://admin:admin123@localhost:5672//")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")
os.environ.setdefault("OPENAI_API_KEY", "sk-test")
os.environ.setdefault("AUTH_PROVIDER", "app")
os.environ.setdefault("APP_AUTH_SECRET", "test-secret")

from openai import (
    APIConnectionError,
    APITimeoutError,
    AuthenticationError,
    BadRequestError,
    InternalServerError,
    PermissionDeniedError,
    RateLimitError,
)
from pydantic import SecretStr

from app.core.config import settings
from app.domains.ai.providers import errors as perr
from app.domains.ai.providers.local import adapter as local_adapter
from app.domains.ai.providers.local.embedding_adapter import OpenAICompatibleEmbeddingProvider
from app.domains.ai.providers.openai import adapter as oa
from app.domains.ai.providers.protocols import EmbeddingRequest
from app.domains.email.providers import factory as email_factory
from app.domains.email.providers.base import EmailMessage
from app.domains.email.providers.capture import CaptureEmailProvider
from app.domains.email.providers.postmark import PostmarkEmailProvider
from app.domains.email.providers.resend import ResendEmailProvider
from app.domains.email.providers.smtp import SMTPEmailProvider

_REQ = httpx.Request("POST", "http://x/v1")


def _resp(status: int) -> httpx.Response:
    return httpx.Response(status, request=_REQ, headers={"retry-after": "7"})


def _errors() -> list[Exception]:
    return [
        RateLimitError("limit sk-abc", response=_resp(429), body=None),
        APITimeoutError(request=_REQ),
        APIConnectionError(request=_REQ),
        AuthenticationError("nope key=zzz", response=_resp(401), body=None),
        PermissionDeniedError("denied", response=_resp(403), body=None),
        BadRequestError("response_format not supported", response=_resp(400), body=None),
        BadRequestError("plain bad", response=_resp(400), body=None),
        InternalServerError("boom", response=_resp(500), body=None),
        OSError("net Bearer abc"),
        ValueError("other"),
    ]


class _Item:
    def __init__(self, text: Any) -> None:
        self.text = text


@pytest.mark.parametrize("module", [oa, local_adapter])
def test_extract_content_and_redact(module: Any) -> None:
    assert module._extract_content([_Item(" a "), _Item(""), _Item(None), _Item("b")]) == "a\nb"
    assert module._extract_content(42) == ""
    assert module._extract_content("  x ") == "x"
    assert module._redact("ok token=abc") == "ok [REDACTED]"
    assert module._redact("clean") == "clean"


@pytest.mark.parametrize("module", [oa, local_adapter])
def test_translate_chat_error_all_branches(module: Any) -> None:
    kinds = [type(module._translate_chat_error(e)) for e in _errors()]
    # OpenAI maps a 401 to the credential-invalidating error (R11-07); local servers do not.
    auth_kind = (
        perr.ProviderAuthenticationError if module is oa else perr.ProviderPolicyBlockedError
    )
    assert kinds == [
        perr.ProviderQuotaExceededError,
        perr.ProviderTimeoutError,
        perr.ProviderUnavailableError,
        auth_kind,
        perr.ProviderPolicyBlockedError,
        perr.UnsupportedCapabilityError,
        perr.InvalidProviderResponseError,
        perr.ProviderInternalError,
        perr.ProviderUnavailableError,
        perr.ProviderInternalError,
    ]
    assert "sk-abc" not in str(module._translate_chat_error(_errors()[0]))


class _Embeddings:
    def __init__(self, result: Any) -> None:
        self.result = result

    async def create(self, *, model: str, input: list[str]) -> Any:
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def _client(result: Any) -> Any:
    return SimpleNamespace(embeddings=_Embeddings(result))


def _data(*pairs: tuple[int, list[float]], usage: Any = None) -> Any:
    return SimpleNamespace(
        data=[SimpleNamespace(index=i, embedding=v) for i, v in pairs], usage=usage
    )


def _local(c: Any) -> Any:
    return OpenAICompatibleEmbeddingProvider(client=c, model_name="m")


def _openai(c: Any) -> Any:
    return oa.OpenAIEmbeddingProvider(client=c, model_name="m")


@pytest.mark.parametrize("provider_factory", [_local, _openai])
@pytest.mark.anyio
async def test_embedding_providers_error_and_shape_paths(provider_factory: Any) -> None:
    req = EmbeddingRequest(texts=["a", "b"], model=None)
    expected = [
        perr.ProviderQuotaExceededError,
        perr.ProviderTimeoutError,
        perr.ProviderUnavailableError,
        perr.ProviderPolicyBlockedError,
        perr.ProviderPolicyBlockedError,
        None,
        None,
        perr.ProviderInternalError,
        perr.ProviderUnavailableError,
        perr.ProviderInternalError,
    ]
    for err, kind in zip(_errors(), expected, strict=True):
        if kind is None:
            continue
        with pytest.raises(kind):
            await provider_factory(_client(err)).embed(req)

    with pytest.raises(perr.InvalidProviderResponseError, match="out of range"):
        await provider_factory(_client(_data((5, [1.0])))).embed(req)
    with pytest.raises(perr.InvalidProviderResponseError, match="missing"):
        await provider_factory(_client(_data((0, [1.0])))).embed(req)

    ok = await provider_factory(_client(_data((1, [2.0]), (0, [1.0])))).embed(req)
    assert ok.vectors == [[1.0], [2.0]]
    assert (ok.prompt_tokens, ok.total_tokens) == (0, 0)
    usage = SimpleNamespace(prompt_tokens=3, total_tokens=4)
    ok2 = await provider_factory(_client(_data((0, [1.0]), (1, [2.0]), usage=usage))).embed(req)
    assert (ok2.prompt_tokens, ok2.total_tokens) == (3, 4)


# --- email providers --------------------------------------------------------


def _msg(**kw: Any) -> EmailMessage:
    base: dict[str, Any] = {
        "to_address": "to@example.com",
        "subject": "Hi",
        "html_body": "<p>x</p>",
        "from_address": "from@example.com",
        "from_name": "Rudix",
    }
    base.update(kw)
    return EmailMessage(**base)


class _FakeClient:
    def __init__(self, response: Any) -> None:
        self.response = response
        self.posts: list[dict[str, Any]] = []

    async def __aenter__(self) -> _FakeClient:
        return self

    async def __aexit__(self, *a: object) -> None:
        return None

    async def post(self, url: str, **kw: Any) -> Any:
        self.posts.append({"url": url, **kw})
        if isinstance(self.response, Exception):
            raise self.response
        return self.response


def _patch_httpx(monkeypatch: pytest.MonkeyPatch, module: str, response: Any) -> _FakeClient:
    fake = _FakeClient(response)
    monkeypatch.setattr(f"app.domains.email.providers.{module}.httpx.AsyncClient", lambda **k: fake)
    return fake


@pytest.mark.anyio
async def test_postmark_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    provider = PostmarkEmailProvider("tok")
    assert provider.provider_name == "postmark"
    ok = httpx.Response(200, json={"MessageID": "m1"})
    fake = _patch_httpx(monkeypatch, "postmark", ok)
    res = await provider.send(_msg(text_body="t", reply_to="r@example.com"))
    assert res.success and res.provider_message_id == "m1"
    payload = fake.posts[0]["json"]
    assert payload["TextBody"] == "t" and payload["ReplyTo"] == "r@example.com"
    assert fake.posts[0]["headers"]["X-Postmark-Server-Token"] == "tok"

    _patch_httpx(monkeypatch, "postmark", httpx.Response(422, text="bad"))
    res = await provider.send(_msg())
    assert not res.success and res.error_detail == "HTTP 422: bad"

    _patch_httpx(monkeypatch, "postmark", RuntimeError("down"))
    res = await provider.send(_msg())
    assert not res.success and res.error_detail == "down"


@pytest.mark.anyio
async def test_resend_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    provider = ResendEmailProvider("key")
    assert provider.provider_name == "resend"
    fake = _patch_httpx(monkeypatch, "resend", httpx.Response(201, json={"id": "r1"}))
    res = await provider.send(_msg(text_body="t", reply_to="r@example.com"))
    assert res.success and res.provider_message_id == "r1"
    assert fake.posts[0]["json"]["text"] == "t"
    assert fake.posts[0]["json"]["reply_to"] == "r@example.com"

    _patch_httpx(monkeypatch, "resend", httpx.Response(500, text="err"))
    res = await provider.send(_msg())
    assert res.error_detail == "HTTP 500: err"

    _patch_httpx(monkeypatch, "resend", RuntimeError("down"))
    res = await provider.send(_msg())
    assert not res.success and res.error_detail == "down"


class _SMTP:
    instances: ClassVar[list[_SMTP]] = []
    fail = False

    def __init__(
        self, host: str, port: int, timeout: float, context: ssl.SSLContext | None = None
    ) -> None:
        self.context = context
        self.calls: list[str] = []
        self.sent: Any = None
        _SMTP.instances.append(self)

    def __enter__(self) -> _SMTP:
        return self

    def __exit__(self, *a: object) -> None:
        return None

    def starttls(self, *, context: ssl.SSLContext) -> None:
        self.context = context
        self.calls.append("starttls")

    def login(self, u: str, p: str) -> None:
        self.calls.append(f"login:{u}")

    def sendmail(self, frm: str, to: list[str], body: str) -> None:
        if _SMTP.fail:
            raise OSError("refused")
        self.calls.append("sendmail")
        self.sent = body


def _verifies(context: ssl.SSLContext | None) -> bool:
    return (
        context is not None and context.check_hostname and context.verify_mode == ssl.CERT_REQUIRED
    )


@pytest.mark.anyio
async def test_smtp_trusts_a_private_ca_in_addition(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    import certifi

    pem = open(certifi.where()).read()
    end = "-----END CERTIFICATE-----"
    ca_file = tmp_path / "ca.pem"
    ca_file.write_text(pem[pem.index("-----BEGIN CERTIFICATE-----") : pem.index(end)] + end + "\n")
    loaded: list[str] = []
    load = ssl.SSLContext.load_verify_locations

    def record(self: ssl.SSLContext, cafile: Any = None, *args: Any, **kwargs: Any) -> None:
        loaded.append(str(cafile))
        load(self, cafile, *args, **kwargs)

    monkeypatch.setattr(ssl.SSLContext, "load_verify_locations", record)
    monkeypatch.setattr(smtplib, "SMTP", _SMTP)
    monkeypatch.setattr(settings, "email_provider", "smtp")
    monkeypatch.setattr(settings, "smtp_tls_ca_file", str(ca_file))
    provider = email_factory.build_email_provider()
    assert (await provider.send(_msg())).success
    assert str(ca_file) in loaded
    assert _verifies(_SMTP.instances[-1].context)

    # Without a readable file nothing is sent.
    monkeypatch.setattr(settings, "smtp_tls_ca_file", str(tmp_path / "missing.pem"))
    refused = await email_factory.build_email_provider().send(_msg())
    assert not refused.success and refused.retryable
    assert _SMTP.instances[-1].calls == []


@pytest.mark.anyio
async def test_smtp_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(smtplib, "SMTP", _SMTP)
    monkeypatch.setattr(smtplib, "SMTP_SSL", _SMTP)
    _SMTP.instances.clear()
    provider = SMTPEmailProvider("h", 587, "u", "p", True, 5.0)
    assert provider.provider_name == "smtp"
    res = await provider.send(_msg(text_body="plain", reply_to="r@example.com"))
    assert res.success and res.provider_message_id
    inst = _SMTP.instances[-1]
    assert inst.calls == ["starttls", "login:u", "sendmail"]
    assert "Reply-To: r@example.com" in inst.sent
    assert _verifies(inst.context)

    implicit_tls = SMTPEmailProvider("h", 465, None, None, True, 5.0)
    await implicit_tls.send(_msg())
    assert _SMTP.instances[-1].calls == ["sendmail"]
    assert _verifies(_SMTP.instances[-1].context)

    plain = SMTPEmailProvider("h", 25, None, None, False, 5.0)
    await plain.send(_msg())
    assert _SMTP.instances[-1].calls == ["sendmail"]
    assert _SMTP.instances[-1].context is None

    _SMTP.fail = True
    try:
        res = await provider.send(_msg())
    finally:
        _SMTP.fail = False
    assert not res.success and res.error_detail == "refused"


@pytest.mark.anyio
async def test_capture_provider(tmp_path: Any) -> None:
    from app.core.config import Environment
    from app.domains.email.providers.capture import CaptureProviderNotAllowed

    with pytest.raises(CaptureProviderNotAllowed):
        CaptureEmailProvider(str(tmp_path), environment=Environment.production)
    provider = CaptureEmailProvider(str(tmp_path / "out"), environment=Environment.test)
    assert provider.provider_name == "capture"
    assert provider.directory == tmp_path / "out"
    res = await provider.send(_msg())
    assert res.success
    assert len(list((tmp_path / "out").glob("*.json"))) == 1


def test_email_factory_branches(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    monkeypatch.setattr(settings, "email_provider", "smtp")
    monkeypatch.setattr(settings, "smtp_password", SecretStr("pw"))
    built = email_factory.build_email_provider()
    assert isinstance(built, SMTPEmailProvider) and built._password == "pw"

    monkeypatch.setattr(settings, "email_provider", "resend")
    monkeypatch.setattr(settings, "resend_api_key", None)
    with pytest.raises(ValueError, match="resend_api_key"):
        email_factory.build_email_provider()
    monkeypatch.setattr(settings, "resend_api_key", SecretStr("k"))
    assert isinstance(email_factory.build_email_provider(), ResendEmailProvider)

    monkeypatch.setattr(settings, "email_provider", "capture")
    monkeypatch.setattr(settings, "email_capture_dir", "")
    with pytest.raises(ValueError, match="email_capture_dir"):
        email_factory.build_email_provider()
    monkeypatch.setattr(settings, "email_capture_dir", str(tmp_path))
    assert isinstance(email_factory.build_email_provider(), CaptureEmailProvider)

    monkeypatch.setattr(settings, "email_provider", "postmark")
    monkeypatch.setattr(settings, "postmark_server_token", None)
    with pytest.raises(ValueError, match="postmark_server_token"):
        email_factory.build_email_provider()
    monkeypatch.setattr(settings, "postmark_server_token", SecretStr("t"))
    assert isinstance(email_factory.build_email_provider(), PostmarkEmailProvider)


@pytest.mark.anyio
async def test_providers_tell_a_refusal_from_a_failure(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    provider = ResendEmailProvider("key")
    for status_code, retryable in ((422, False), (429, True), (503, True)):
        answer = httpx.Response(status_code, text="no mailbox to@example.com")
        fake = _patch_httpx(monkeypatch, "resend", answer)
        result = await provider.send(_msg(idempotency_key="m-1"))
        assert result.retryable is retryable
        assert result.error_detail == f"HTTP {status_code}: no mailbox [recipient]"
        assert fake.posts[0]["headers"]["Idempotency-Key"] == "m-1"
    assert "to@example.com" not in caplog.text


@pytest.mark.parametrize(
    ("error", "retryable"),
    [
        (smtplib.SMTPRecipientsRefused({"to@example.com": (550, b"unknown")}), False),
        (smtplib.SMTPRecipientsRefused({"to@example.com": (450, b"busy")}), True),
        (smtplib.SMTPAuthenticationError(535, b"wrong password"), True),
        (smtplib.SMTPDataError(554, b"refused"), False),
        (smtplib.SMTPDataError(451, b"later"), True),
        (TimeoutError("slow"), True),
    ],
)
@pytest.mark.anyio
async def test_smtp_retries_only_what_can_change(
    monkeypatch: pytest.MonkeyPatch, error: Exception, retryable: bool
) -> None:
    class Refusing(_SMTP):
        def sendmail(self, frm: str, to: list[str], body: str) -> None:
            assert "Message-ID: <m-1@rudix>" in body
            raise error

    monkeypatch.setattr(smtplib, "SMTP", Refusing)
    result = await SMTPEmailProvider("h", 25, None, None, False, 5.0).send(
        _msg(idempotency_key="m-1")
    )
    assert result.success is False and result.retryable is retryable
    assert "to@example.com" not in str(result.error_detail)


def test_headers_stay_on_one_line() -> None:
    message = _msg(subject="Hi\r\nBcc: x@evil.test", from_name="A\nB", reply_to="r@example.com\n")
    assert (message.subject, message.from_name) == ("Hi Bcc: x@evil.test", "A B")
    assert message.reply_to == "r@example.com"


def test_email_metric_counts_by_type_and_status(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core.metrics_email import EMAIL_MESSAGES_TOTAL, record_email_message

    counter = EMAIL_MESSAGES_TOTAL.labels(event_type="role_changed", status="sent")
    before = counter._value.get()
    monkeypatch.setattr(settings, "metrics_enabled", False)
    record_email_message("role_changed", "sent")
    assert counter._value.get() == before
    monkeypatch.setattr(settings, "metrics_enabled", True)
    record_email_message("role_changed", "sent")
    assert counter._value.get() == before + 1
