"""docproc client, token signer, settings, and metrics (R15-03)."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import re
from pathlib import Path
from typing import Any, cast

import httpx
import pytest
from pydantic import SecretStr, ValidationError

from app.clients import docproc_client, factory
from app.clients.docproc_client import (
    CircuitBreaker,
    DocprocClient,
    DocprocError,
    DocprocJob,
    get_docproc_breaker,
    reset_docproc_breaker,
)
from app.clients.docproc_token import (
    DocprocOperation,
    TokenClaims,
    issue_token,
    sign_claims,
)
from app.core import metrics_docproc
from app.core.config import settings
from app.core.settings.workers import WorkersSettings

SECRET = b"0123456789abcdef0123456789abcdef"
ORG = "0b6f3d2a-1c4e-4a8b-9e2f-3d5c7a9b1e0f"
DOC = "5a1d9c3e-7b2f-4e6a-8c0d-1f3b5d7e9a2c"
PREFIX = f"uploads/{ORG}/u/{DOC}"
KEY = f"{PREFIX}.pdf"
FIXTURE = (
    Path(__file__).resolve().parents[2] / "services/docproc/crates/core/tests/fixtures/token_v1.txt"
)


def _claims(token: str) -> dict[str, Any]:
    payload = token.split(".")[1]
    padded = payload + "=" * (-len(payload) % 4)
    return json.loads(base64.urlsafe_b64decode(padded))


def _verifies(token: str, secret: bytes = SECRET) -> bool:
    version, payload, signature = token.split(".")
    digest = hmac.new(secret, f"{version}.{payload}".encode(), hashlib.sha256).digest()
    expected = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
    return hmac.compare_digest(expected, signature)


# --- token -----------------------------------------------------------------------------


def test_signer_reproduces_the_rust_known_answer_vector() -> None:
    claims = TokenClaims(
        op=DocprocOperation.ocr,
        org=ORG,
        doc=DOC,
        prefix=PREFIX,
        iat=1000,
        exp=1120,
        nonce="n" * 16,
    )
    assert sign_claims(claims, SECRET) == FIXTURE.read_text().strip()


def test_signer_refuses_a_short_secret() -> None:
    claims = TokenClaims(DocprocOperation.ocr, ORG, DOC, PREFIX, 1, 2, "n" * 16)
    with pytest.raises(ValueError, match="at least 32 bytes"):
        sign_claims(claims, b"short")


def test_issue_token_scopes_and_draws_a_fresh_nonce() -> None:
    kwargs: dict[str, Any] = {
        "operation": DocprocOperation.normalize_scan,
        "organization_id": ORG,
        "document_id": DOC,
        "prefix": PREFIX,
        "secret": SECRET,
        "now": 5000,
        "ttl_seconds": 120,
    }
    first, second = issue_token(**kwargs), issue_token(**kwargs)
    claims = _claims(first)
    assert list(claims) == ["op", "org", "doc", "prefix", "iat", "exp", "nonce"]
    assert claims["op"] == "normalize-scan"
    assert (claims["org"], claims["doc"], claims["prefix"]) == (ORG, DOC, PREFIX)
    assert (claims["iat"], claims["exp"]) == (5000, 5120)
    assert 16 <= len(claims["nonce"]) <= 128
    assert claims["nonce"] != _claims(second)["nonce"]
    assert _verifies(first)
    assert not _verifies(first, b"x" * 32)
    assert DocprocOperation.extract.path == "/v1/extract"


# --- client ----------------------------------------------------------------------------


def _job(**overrides: Any) -> DocprocJob:
    values: dict[str, Any] = {
        "operation": DocprocOperation.ocr,
        "organization_id": ORG,
        "document_id": DOC,
        "object_key": KEY,
        "prefix": PREFIX,
        "request_id": f"{DOC}.base.ocr.rust",
        "options": {"dpi": 300},
    }
    values.update(overrides)
    return DocprocJob(**values)


def _ok(request: httpx.Request, manifest: Any = None) -> httpx.Response:
    body = json.loads(request.content)
    return httpx.Response(
        200,
        json={
            "request_id": body["request_id"],
            "operation": request.url.path.rsplit("/", 1)[1],
            "manifest": {"pages": 2} if manifest is None else manifest,
        },
    )


def _error(status: int, code: str | None, headers: dict[str, str] | None = None) -> Any:
    def respond(_request: httpx.Request) -> httpx.Response:
        if code is None:
            return httpx.Response(status, text="not json", headers=headers)
        error = {"code": code, "message": "fixed", "retryable": False}
        return httpx.Response(status, json={"error": error}, headers=headers)

    return respond


class Harness:
    def __init__(
        self,
        *responders: Any,
        threshold: int = 5,
        retries: int = 2,
        budget: float = 60.0,
        sleep_for_real: bool = False,
    ) -> None:
        self.requests: list[httpx.Request] = []
        self.sleeps: list[float] = []
        self.now = 1000.0
        self._responders = list(responders)
        self.breaker = CircuitBreaker(threshold=threshold, reset_seconds=30, clock=lambda: self.now)

        async def handler(request: httpx.Request) -> httpx.Response:
            self.requests.append(request)
            responder = (
                self._responders.pop(0) if len(self._responders) > 1 else self._responders[0]
            )
            response = responder(request)
            if asyncio.iscoroutine(response):
                response = await response
            return cast(httpx.Response, response)

        async def sleep(seconds: float) -> None:
            self.sleeps.append(seconds)
            if sleep_for_real:
                await asyncio.sleep(seconds)

        self.client = DocprocClient(
            http=httpx.AsyncClient(
                transport=httpx.MockTransport(handler), base_url="http://docproc:8091"
            ),
            secret=SECRET,
            token_ttl_seconds=120,
            max_retries=retries,
            backoff_seconds=0.5,
            backoff_max_seconds=4.0,
            breaker=self.breaker,
            call_budget_seconds=budget,
            clock=lambda: self.now,
            sleep=sleep,
        )

    def token(self, index: int) -> str:
        return self.requests[index].headers["Authorization"].removeprefix("Bearer ")


async def test_success_posts_the_contract_body_with_a_scoped_token() -> None:
    harness = Harness(_ok)
    async with harness.client as client:
        response = await client.run(_job())
    assert response.manifest == {"pages": 2}
    assert response.attempts == 1
    assert response.operation is DocprocOperation.ocr
    request = harness.requests[0]
    assert request.url.path == "/v1/ocr"
    assert json.loads(request.content) == {
        "request_id": f"{DOC}.base.ocr.rust",
        "organization_id": ORG,
        "document_id": DOC,
        "object_key": KEY,
        "options": {"dpi": 300},
    }
    token = harness.token(0)
    assert _verifies(token)
    claims = _claims(token)
    assert (claims["op"], claims["org"], claims["doc"]) == ("ocr", ORG, DOC)
    assert claims["prefix"] == PREFIX and claims["exp"] - claims["iat"] == 120


async def test_busy_is_retried_with_retry_after_and_a_new_token_same_request_id() -> None:
    harness = Harness(
        _error(429, "busy", {"Retry-After": "3"}),
        _error(503, "storage_unavailable"),
        _ok,
    )
    response = await harness.client.run(_job())
    assert response.attempts == 3
    # Retry-After 3 s beats the 0.5 s base; then 0.5 * 2 = 1 s.
    assert harness.sleeps == [3.0, 1.0]
    bodies = [json.loads(r.content)["request_id"] for r in harness.requests]
    assert len(set(bodies)) == 1
    nonces = {_claims(harness.token(i))["nonce"] for i in range(3)}
    assert len(nonces) == 3
    assert harness.breaker.failures == 0


async def test_backoff_is_capped() -> None:
    harness = Harness(_error(429, None, {"Retry-After": "60"}), _ok)
    await harness.client.run(_job())
    assert harness.sleeps == [4.0]


@pytest.mark.parametrize(
    ("status", "code", "reason", "attempts"),
    [
        (500, "internal", "internal", 3),
        (504, "timeout", "timeout", 3),
        (502, None, "internal", 3),
        (429, None, "busy", 3),
        (501, "not_implemented", "not_implemented", 1),
        (401, "unauthorized", "rejected", 1),
        (403, "forbidden", "rejected", 1),
        (404, "object_not_found", "rejected", 1),
        (413, "payload_too_large", "rejected", 1),
        (422, "invalid_request", "rejected", 1),
        (418, None, "rejected", 1),
        (400, "something_new", "rejected", 1),
    ],
)
async def test_failures_map_to_safe_reasons(
    status: int, code: str | None, reason: str, attempts: int
) -> None:
    harness = Harness(_error(status, code))
    with pytest.raises(DocprocError) as caught:
        await harness.client.run(_job())
    error = caught.value
    assert (error.reason, error.status, error.attempts) == (reason, status, attempts)
    assert len(harness.requests) == attempts
    assert str(error) == f"docproc call failed: {reason}"
    # Retryable failures count toward the circuit, client errors do not.
    assert harness.breaker.failures == (1 if error.retryable else 0)


async def test_transport_errors_are_retried_then_reported() -> None:
    def timeout(_request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow")

    def refused(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    harness = Harness(timeout, retries=0)
    with pytest.raises(DocprocError) as caught:
        await harness.client.run(_job())
    assert caught.value.reason == "timeout"

    harness = Harness(refused, retries=1)
    with pytest.raises(DocprocError) as caught:
        await harness.client.run(_job())
    assert (caught.value.reason, caught.value.attempts) == ("unavailable", 2)


@pytest.mark.parametrize(
    "respond",
    [
        lambda r: httpx.Response(200, text="{"),
        lambda r: httpx.Response(200, json=[1]),
        lambda r: _ok(r, manifest=[]),
        lambda r: httpx.Response(
            200, json={"request_id": "other", "operation": "ocr", "manifest": {}}
        ),
        lambda r: httpx.Response(
            200,
            json={
                "request_id": json.loads(r.content)["request_id"],
                "operation": "chunk",
                "manifest": {},
            },
        ),
    ],
)
async def test_unusable_success_bodies_are_bad_responses(respond: Any) -> None:
    harness = Harness(respond, retries=0)
    with pytest.raises(DocprocError) as caught:
        await harness.client.run(_job())
    assert caught.value.reason == "bad_response"


async def test_max_retries_override_disables_retries() -> None:
    harness = Harness(_error(503, "storage_unavailable"))
    with pytest.raises(DocprocError):
        await harness.client.run(_job(), max_retries=0)
    assert len(harness.requests) == 1


async def test_circuit_opens_then_half_opens_and_closes() -> None:
    harness = Harness(_error(500, "internal"), threshold=2, retries=0)
    for _ in range(2):
        with pytest.raises(DocprocError):
            await harness.client.run(_job())
    assert harness.breaker.is_open
    with pytest.raises(DocprocError) as caught:
        await harness.client.run(_job())
    assert caught.value.reason == "circuit_open"
    assert len(harness.requests) == 2

    # After the reset interval one probe goes through; a failure re-opens at once.
    harness.now += 31
    with pytest.raises(DocprocError) as caught:
        await harness.client.run(_job())
    assert caught.value.reason == "internal"
    with pytest.raises(DocprocError) as caught:
        await harness.client.run(_job())
    assert caught.value.reason == "circuit_open"

    harness._responders = [_ok]
    harness.now += 31
    assert (await harness.client.run(_job())).manifest == {"pages": 2}
    assert not harness.breaker.is_open and harness.breaker.failures == 0


async def test_a_non_retryable_answer_closes_a_half_open_circuit() -> None:
    harness = Harness(_error(500, "internal"), threshold=1, retries=0)
    with pytest.raises(DocprocError):
        await harness.client.run(_job())
    assert harness.breaker.is_open
    # The probe gets a 501: the service is reachable, so the circuit closes.
    harness._responders = [_error(501, "not_implemented")]
    harness.now += 31
    with pytest.raises(DocprocError) as caught:
        await harness.client.run(_job())
    assert caught.value.reason == "not_implemented"
    assert not harness.breaker.is_open and harness.breaker.failures == 0
    # A rejected answer between retryable failures resets the consecutive count.
    harness = Harness(_error(500, "internal"), threshold=2, retries=0)
    for responder in (_error(500, "internal"), _error(401, "unauthorized")):
        harness._responders = [responder]
        with pytest.raises(DocprocError):
            await harness.client.run(_job())
    assert harness.breaker.failures == 0


async def test_a_hung_service_is_bounded_by_the_call_budget() -> None:
    async def hang(_request: httpx.Request) -> httpx.Response:
        await asyncio.Event().wait()
        raise AssertionError("unreachable")

    harness = Harness(hang, budget=0.05)
    with pytest.raises(DocprocError) as caught:
        await harness.client.run(_job())
    assert (caught.value.reason, caught.value.attempts) == ("timeout", 1)
    assert len(harness.requests) == 1
    assert harness.breaker.failures == 1


async def test_retries_and_backoff_stop_at_the_call_budget() -> None:
    # Each backoff would sleep 0.5 s and more; the 0.1 s budget ends the call first.
    harness = Harness(_error(503, "storage_unavailable"), budget=0.1, sleep_for_real=True)
    with pytest.raises(DocprocError) as caught:
        await harness.client.run(_job())
    assert (caught.value.reason, caught.value.attempts) == ("timeout", 1)
    assert harness.sleeps == [0.5]
    assert harness.breaker.failures == 1


async def test_failure_log_carries_ids_only(monkeypatch: pytest.MonkeyPatch) -> None:
    events: list[tuple[str, dict[str, Any]]] = []

    class Recorder:
        def warning(self, event: str, **fields: Any) -> None:
            events.append((event, fields))

    monkeypatch.setattr(docproc_client, "logger", Recorder())
    harness = Harness(_error(403, "forbidden"))
    with pytest.raises(DocprocError):
        await harness.client.run(_job(options={"secret_option": "document text"}))
    event, fields = events[0]
    assert event == "docproc.call.failed"
    assert fields["reason"] == "rejected" and fields["status"] == 403
    rendered = json.dumps(fields)
    for leaked in (KEY, PREFIX, "document text", harness.token(0), SECRET.decode()):
        assert leaked not in rendered


def test_process_breaker_is_shared_and_resettable() -> None:
    reset_docproc_breaker()
    first = get_docproc_breaker(threshold=3, reset_seconds=10)
    assert get_docproc_breaker(threshold=9, reset_seconds=99) is first
    assert first.threshold == 3
    reset_docproc_breaker()
    assert get_docproc_breaker(threshold=4, reset_seconds=10) is not first
    reset_docproc_breaker()


# --- factory and settings --------------------------------------------------------------


def _configured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "docproc_url", "http://docproc:8091/")
    monkeypatch.setattr(settings, "docproc_shared_secret", SecretStr(SECRET.decode()))


async def test_factory_builds_a_client_from_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    reset_docproc_breaker()
    _configured(monkeypatch)
    client = factory.create_docproc_client(settings)
    assert str(client._http.base_url) == "http://docproc:8091"
    assert client._secret == SECRET
    assert client._breaker is get_docproc_breaker(threshold=1, reset_seconds=1)
    assert client._call_budget_seconds == settings.docproc_call_budget_seconds
    await client.aclose()
    assert client._http.is_closed
    reset_docproc_breaker()


def test_factory_refuses_without_url_or_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "docproc_url", None)
    with pytest.raises(DocprocError) as caught:
        factory.create_docproc_client(settings)
    assert caught.value.reason == "not_configured"


def test_engine_settings_default_to_python_and_need_docproc() -> None:
    defaults = WorkersSettings()
    engines = (
        defaults.ingest_ocr_engine,
        defaults.ingest_pdf_engine,
        defaults.ingest_chunk_engine,
        defaults.ingest_clean_engine,
    )
    assert engines == ("python",) * 4
    assert defaults.docproc_url is None and defaults.docproc_shared_secret is None
    with pytest.raises(ValidationError, match="DOCPROC_URL and DOCPROC_SHARED_SECRET"):
        WorkersSettings(ingest_ocr_engine="shadow")
    with pytest.raises(ValidationError, match="DOCPROC_URL and DOCPROC_SHARED_SECRET"):
        WorkersSettings(ingest_chunk_engine="rust", docproc_url="http://docproc:8091")
    with pytest.raises(ValidationError, match="at least 32 bytes"):
        WorkersSettings(docproc_shared_secret="short")
    with pytest.raises(ValidationError):
        WorkersSettings(ingest_pdf_engine="go")
    configured = WorkersSettings(
        ingest_clean_engine="rust",
        docproc_url="http://docproc:8091",
        docproc_shared_secret="s" * 32,
    )
    assert configured.ingest_clean_engine == "rust"
    assert "s" * 32 not in repr(configured)


@pytest.mark.parametrize(
    ("overrides", "task"),
    [
        # 4 calls x 200 s > 1500 / 2 for the inline documents.process task.
        ({"docproc_call_budget_seconds": 200}, "documents.process"),
        # A shadow wait longer than the budget is what bounds the stage.
        (
            {"docproc_call_budget_seconds": 10, "docproc_shadow_wait_seconds": 400},
            "documents.ingest.extract",
        ),
        # A shortened task limit is checked too.
        (
            {"celery_task_time_limits": {"documents.ingest.chunk": {"soft": 300, "hard": 360}}},
            "documents.ingest.chunk",
        ),
    ],
)
def test_call_budget_stays_within_half_the_task_soft_limits(
    overrides: dict[str, Any], task: str
) -> None:
    docproc = {"docproc_url": "http://docproc:8091", "docproc_shared_secret": "s" * 32}
    with pytest.raises(ValidationError, match=re.escape(task)):
        WorkersSettings(ingest_ocr_engine="rust", **docproc, **overrides)
    # The python engine never calls docproc, so the rule is not applied.
    assert WorkersSettings(**overrides).ingest_ocr_engine == "python"
    # The defaults pass.
    defaults = WorkersSettings(ingest_ocr_engine="shadow", **docproc)
    assert defaults.docproc_call_budget_seconds == 180.0
    assert defaults.docproc_shadow_wait_seconds == 30.0


def test_call_budget_uses_the_default_soft_limit_for_an_unlisted_task() -> None:
    unlisted = WorkersSettings.model_construct(
        celery_task_time_limits={},
        celery_task_default_soft_time_limit=1500,
        docproc_call_budget_seconds=180.0,
        docproc_shadow_wait_seconds=30.0,
    )
    unlisted._check_docproc_budget()
    short = unlisted.model_copy(update={"celery_task_default_soft_time_limit": 300})
    with pytest.raises(ValueError, match=re.escape("documents.ingest.extract")):
        short._check_docproc_budget()


# --- metrics ---------------------------------------------------------------------------


def _value(name: str, labels: dict[str, str]) -> float:
    return float(metrics_docproc.registry.get_sample_value(name, labels) or 0.0)


def test_metrics_record_when_enabled_and_skip_when_disabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "metrics_enabled", True)
    labels = {"stage": "ocr", "reason": "timeout"}
    before = _value("rudix_docproc_fallback_total", labels)
    metrics_docproc.record_docproc_fallback("ocr", "timeout")
    assert _value("rudix_docproc_fallback_total", labels) == before + 1

    field_labels = {"stage": "chunk", "field": "text"}
    before_field = _value("rudix_docproc_shadow_diff_fields_total", field_labels)
    metrics_docproc.record_docproc_shadow("chunk", "mismatch", ["text"])
    assert _value("rudix_docproc_shadow_diff_fields_total", field_labels) == before_field + 1

    permanent_labels = {"stage": "pdf", "reason": "pdf_encrypted"}
    before_permanent = _value("rudix_docproc_permanent_total", permanent_labels)
    metrics_docproc.record_docproc_permanent("pdf", "pdf_encrypted")
    assert _value("rudix_docproc_permanent_total", permanent_labels) == before_permanent + 1

    rust_labels = {"stage": "clean"}
    before_rust = _value("rudix_docproc_rust_total", rust_labels)
    metrics_docproc.record_docproc_rust("clean")
    assert _value("rudix_docproc_rust_total", rust_labels) == before_rust + 1

    call_labels = {"operation": "ocr", "outcome": "ok"}
    before_call = _value("rudix_docproc_client_calls_total", call_labels)
    metrics_docproc.record_docproc_client_call("ocr", "ok")
    assert _value("rudix_docproc_client_calls_total", call_labels) == before_call + 1

    # A wrong label set is swallowed, never raised into the stage.
    metrics_docproc._inc(metrics_docproc.DOCPROC_FALLBACK_TOTAL, wrong="x")

    monkeypatch.setattr(settings, "metrics_enabled", False)
    metrics_docproc.record_docproc_fallback("ocr", "timeout")
    assert _value("rudix_docproc_fallback_total", labels) == before + 1
