from __future__ import annotations

import socket
import struct
from types import SimpleNamespace
from typing import Any

import pytest
from botocore.exceptions import ClientError

from app.clients import clamav_client as clam
from app.clients import object_storage_client as storage_client
from app.clients import rabbitmq_client as rabbit
from app.domains.connectors.sdk.rate_limits import parse_retry_after, raise_for_rate_limit
from app.domains.connectors.services.provider_adapter import ConnectorRateLimitError

# ---------------------------------------------------------------- ClamAV


class _FakeSock:
    def __init__(self, replies: list[bytes]) -> None:
        self.sent: list[bytes] = []
        self._replies = list(replies)
        self.timeout: float | None = None

    def __enter__(self) -> _FakeSock:
        return self

    def __exit__(self, *args: Any) -> None:
        return None

    def settimeout(self, value: float) -> None:
        self.timeout = value

    def sendall(self, data: bytes) -> None:
        self.sent.append(data)

    def recv(self, size: int) -> bytes:
        return self._replies.pop(0) if self._replies else b""


def test_scan_bytes_streams_chunks_and_parses_clean(monkeypatch: pytest.MonkeyPatch) -> None:
    sock = _FakeSock([b"stream: OK\0"])
    seen: dict[str, Any] = {}

    def fake_connect(addr: tuple[str, int], timeout: float) -> _FakeSock:
        seen["addr"] = addr
        seen["timeout"] = timeout
        return sock

    monkeypatch.setattr(socket, "create_connection", fake_connect)
    client = clam.ClamAVClient(host="clam", port=3310, timeout_seconds=2.0, chunk_size=4)
    result = client.scan_bytes(b"abcdefghij")

    assert result.status == "clean"
    assert seen == {"addr": ("clam", 3310), "timeout": 2.0}
    assert sock.sent == [
        b"zINSTREAM\0",
        struct.pack(">I", 4),
        b"abcd",
        struct.pack(">I", 4),
        b"efgh",
        struct.pack(">I", 2),
        b"ij",
        struct.pack(">I", 0),
    ]


def test_scan_bytes_rejects_empty_content() -> None:
    client = clam.ClamAVClient(host="h", port=1, timeout_seconds=1)
    with pytest.raises(clam.ClamAVProtocolError, match="empty"):
        client.scan_bytes(b"")


def test_scan_bytes_maps_socket_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    client = clam.ClamAVClient(host="h", port=1, timeout_seconds=1)

    def boom_timeout(*a: Any, **k: Any) -> None:
        raise TimeoutError

    monkeypatch.setattr(socket, "create_connection", boom_timeout)
    with pytest.raises(clam.ClamAVUnavailableError, match="timed out"):
        client.scan_bytes(b"x")

    def boom_os(*a: Any, **k: Any) -> None:
        raise ConnectionRefusedError

    monkeypatch.setattr(socket, "create_connection", boom_os)
    with pytest.raises(clam.ClamAVUnavailableError, match="unavailable"):
        client.scan_bytes(b"x")


def test_scan_bytes_empty_daemon_response_is_protocol_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(socket, "create_connection", lambda *a, **k: _FakeSock([]))
    client = clam.ClamAVClient(host="h", port=1, timeout_seconds=1)
    with pytest.raises(clam.ClamAVProtocolError, match="empty clamav response"):
        client.scan_bytes(b"x")


def test_scan_bytes_infected_multi_recv(monkeypatch: pytest.MonkeyPatch) -> None:
    sock = _FakeSock([b"stream: Eicar", b"-Test FOUND\n"])
    monkeypatch.setattr(socket, "create_connection", lambda *a, **k: sock)
    client = clam.ClamAVClient(host="h", port=1, timeout_seconds=1)
    result = client.scan_bytes(b"x")
    assert result.status == "infected"
    assert result.signature == "Eicar-Test"


def test_parse_found_without_colon_and_empty_signature() -> None:
    assert clam.ClamAVClient._parse_response("Win.Test FOUND").signature == "Win.Test"


def test_init_clamav_disabled_and_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(clam.settings, "malware_scan_enabled", False)
    monkeypatch.setattr(clam, "clamav_client", object())
    clam.init_clamav()
    assert clam.clamav_client is None
    assert clam.get_clamav_client(lazy_init=False) is None

    monkeypatch.setattr(clam.settings, "malware_scan_enabled", True)
    clam.init_clamav()
    assert isinstance(clam.clamav_client, clam.ClamAVClient)
    assert clam.get_clamav_client(lazy_init=False) is clam.clamav_client
    clam.close_clamav()
    assert clam.clamav_client is None


def test_get_clamav_client_lazy_init_and_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(clam, "clamav_client", None)
    monkeypatch.setattr(clam.settings, "malware_scan_enabled", True)
    created = clam.get_clamav_client()
    assert isinstance(created, clam.ClamAVClient)

    monkeypatch.setattr(clam, "clamav_client", None)

    def fail() -> None:
        raise RuntimeError("nope")

    monkeypatch.setattr(clam, "init_clamav", fail)
    assert clam.get_clamav_client() is None


# ---------------------------------------------------------------- Object storage


def _client_error(code: str) -> ClientError:
    return ClientError({"Error": {"Code": code}}, "HeadBucket")


class _FakeS3:
    def __init__(self, head_error: Exception | None = None) -> None:
        self.head_error = head_error
        self.created: list[str] = []
        self.closed = False

    def head_bucket(self, Bucket: str) -> None:
        if self.head_error:
            raise self.head_error

    def create_bucket(self, Bucket: str) -> None:
        self.created.append(Bucket)

    def close(self) -> None:
        self.closed = True


def test_object_storage_init_bootstrap_creates_missing_bucket(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FakeS3(_client_error("404"))
    monkeypatch.setattr(storage_client, "create_object_storage_client", lambda cfg: fake)
    monkeypatch.setattr(storage_client.settings, "object_storage_bootstrap_bucket", True)
    storage_client.init_object_storage()
    assert storage_client.object_storage_client is fake
    assert fake.created == [storage_client.settings.object_storage_bucket]
    storage_client.close_object_storage()
    assert fake.closed and storage_client.object_storage_client is None


def test_object_storage_init_without_bootstrap_probes_bucket(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FakeS3()
    monkeypatch.setattr(storage_client, "create_object_storage_client", lambda cfg: fake)
    monkeypatch.setattr(storage_client.settings, "object_storage_bootstrap_bucket", False)
    storage_client.init_object_storage()
    assert storage_client.get_object_storage_client(lazy_init=False) is fake
    assert storage_client.check_object_storage_health() is True
    storage_client.close_object_storage()


def test_object_storage_init_failure_closes_client(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _FakeS3(_client_error("403"))
    monkeypatch.setattr(storage_client, "create_object_storage_client", lambda cfg: fake)
    monkeypatch.setattr(storage_client.settings, "object_storage_bootstrap_bucket", True)
    storage_client.init_object_storage()
    assert storage_client.object_storage_client is None
    assert fake.closed is True


def test_ensure_bucket_requires_client_and_existing_bucket(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(storage_client, "object_storage_client", None)
    with pytest.raises(RuntimeError, match="not initialized"):
        storage_client.ensure_object_storage_bucket()
    fake = _FakeS3()
    monkeypatch.setattr(storage_client, "object_storage_client", fake)
    storage_client.ensure_object_storage_bucket()
    assert fake.created == []


def test_get_object_storage_client_lazy_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(storage_client, "object_storage_client", None)
    assert storage_client.get_object_storage_client(lazy_init=False) is None
    fake = _FakeS3()
    monkeypatch.setattr(storage_client, "create_object_storage_client", lambda cfg: fake)
    monkeypatch.setattr(storage_client.settings, "object_storage_bootstrap_bucket", False)
    assert storage_client.get_object_storage_client() is fake

    monkeypatch.setattr(storage_client, "object_storage_client", None)

    def fail() -> None:
        raise RuntimeError("x")

    monkeypatch.setattr(storage_client, "init_object_storage", fail)
    assert storage_client.get_object_storage_client() is None


def test_check_object_storage_health_failure_modes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(storage_client, "object_storage_client", None)
    assert storage_client.check_object_storage_health() is False
    monkeypatch.setattr(storage_client, "object_storage_client", _FakeS3(_client_error("500")))
    assert storage_client.check_object_storage_health() is False
    monkeypatch.setattr(storage_client, "object_storage_client", _FakeS3(RuntimeError("down")))
    assert storage_client.check_object_storage_health() is False


# ---------------------------------------------------------------- RabbitMQ


def test_rabbitmq_sanitize_url_strips_credentials() -> None:
    out = rabbit._sanitize_url("amqp://user:secret@mq.local:5673/vhost")
    assert out == "amqp://mq.local:5673/vhost"
    assert "secret" not in out


def test_rabbitmq_init_close_and_broker_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rabbit.settings, "rabbitmq_url", "amqp://u:p@mq.local:5673/")
    rabbit.init_rabbitmq()
    assert rabbit._rabbitmq_host_port() == ("mq.local", 5673)
    assert rabbit.rabbitmq_broker_url() == "amqp://u:p@mq.local:5673/"
    rabbit.close_rabbitmq()
    assert rabbit._rabbitmq_endpoint is None
    assert rabbit._rabbitmq_host_port() == ("mq.local", 5673)


def test_rabbitmq_init_failure_resets_endpoint(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rabbit.settings, "rabbitmq_url", "amqp://u:p@/")
    with pytest.raises(ValueError, match="missing host"):
        rabbit.init_rabbitmq()
    assert rabbit._rabbitmq_endpoint is None


def test_redis_result_backend_url_follows_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rabbit.settings, "celery_result_backend_enabled", False)
    assert rabbit.redis_result_backend_url() is None
    monkeypatch.setattr(rabbit.settings, "celery_result_backend_enabled", True)
    assert rabbit.redis_result_backend_url() == str(rabbit.settings.redis_url)


@pytest.mark.asyncio
async def test_check_rabbitmq_health(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rabbit, "_rabbitmq_endpoint", ("h", 1))
    monkeypatch.setattr(socket, "create_connection", lambda *a, **k: _FakeSock([]))
    assert await rabbit.check_rabbitmq_health(0.5) is True

    def refuse(*a: Any, **k: Any) -> None:
        raise OSError("refused")

    monkeypatch.setattr(socket, "create_connection", refuse)
    assert await rabbit.check_rabbitmq_health() is False


# ---------------------------------------------------------------- SDK rate limits


def test_parse_retry_after_variants() -> None:
    assert parse_retry_after({}) == 60
    assert parse_retry_after({"Retry-After": "7"}) == 7
    assert parse_retry_after({"retry-after": "0"}) == 1
    assert parse_retry_after({"Retry-After": "garbage"}, default_seconds=9) == 9
    assert parse_retry_after({"Retry-After": "Wed, 21 Oct 2015 07:28:00 GMT"}) == 1
    headers = SimpleNamespace(get=lambda k: "12" if k == "Retry-After" else None)
    assert parse_retry_after(headers) == 12

    class Boom:
        def get(self, key: str) -> str:
            raise RuntimeError

    assert parse_retry_after(Boom(), default_seconds=5) == 5


def test_raise_for_rate_limit() -> None:
    raise_for_rate_limit(200, {})
    with pytest.raises(ConnectorRateLimitError) as exc:
        raise_for_rate_limit(429, {"Retry-After": "30"})
    assert exc.value.retry_after_seconds == 30
