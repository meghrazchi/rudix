"""Connecting with a key: who may, what is checked, and that the key is in the vault only."""

from tests.cov_http3_support import seed_org, seed_principal, seed_user

# isort: split
import asyncio
import logging
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
from httpx import AsyncClient
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from structlog.testing import capture_logs

from app.core.config import settings
from app.domains.connectors.schemas.connectors import ProviderCapabilities, ProviderRegistration
from app.domains.connectors.schemas.sign_in import ProviderKeySignIn, SignInField
from app.domains.connectors.sdk.testing import FakeProviderAdapter
from app.domains.connectors.services.credential_vault import CredentialVault
from app.domains.connectors.services.key_sign_in import KeySignInError, KeySignInService
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ItemPage,
    SourcePage,
    SyncAdapterRegistry,
    default_sync_adapter_registry,
)
from app.domains.connectors.services.provider_registry import ProviderRegistry
from app.domains.connectors.services.setup import ConnectorSetupService
from app.domains.connectors.services.sync.schedule import full_pass_requested
from app.domains.connectors.services.sync_engine import ConnectorSyncEngine
from app.interfaces.http import connectors as connectors_http
from app.interfaces.http.connector_key_sign_in import router
from app.models.collection import Collection
from app.models.connector import ConnectorConnection
from app.models.connector_credential import ConnectorCredential
from app.models.connector_sync import ConnectorSyncJob
from app.models.enums import ConnectorAuthType, OrganizationRole
from app.models.usage import AuditLog

pytest_plugins = ["tests.cov_http3_support"]

BASE = "/api/v1/connectors"
SECRET = "placeholder-secret-one"
NEW_SECRET = "placeholder-secret-two"
FIELDS = {
    "access_key_id": "PLACEHOLDERKEYID",
    "secret_access_key": SECRET,
    "region": "eu-central-1",
    "bucket": "example-bucket",
}
Answer = Callable[[httpx.Request], httpx.Response]


def _empty_bucket(request: httpx.Request) -> httpx.Response:
    prefix = request.url.params.get("prefix", "")
    return httpx.Response(
        200,
        text=f"<ListBucketResult><Name>{request.url.host.split('.')[0]}</Name>"
        f"<Prefix>{prefix}</Prefix><IsTruncated>false</IsTruncated></ListBucketResult>",
    )


def _error(status: int, code: str) -> Answer:
    return lambda _: httpx.Response(status, text=f"<Error><Code>{code}</Code></Error>")


class Aws:
    def __init__(self) -> None:
        self.answer: Any = _empty_bucket
        self.asked: list[httpx.Request] = []

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        self.asked.append(request)
        answer = self.answer(request)
        return await answer if asyncio.iscoroutine(answer) else answer


@pytest.fixture
def aws(monkeypatch: pytest.MonkeyPatch) -> Aws:
    service = Aws()
    adapter = default_sync_adapter_registry.require("amazon_s3")
    monkeypatch.setattr(adapter, "_transport", httpx.MockTransport(service))
    return service


async def _connect(
    client: AsyncClient, headers: dict[str, str], *, fields: Any = None, **changes: Any
) -> httpx.Response:
    body = {"provider_key": "amazon_s3", "credentials": fields or FIELDS, **changes}
    return await client.post(f"{BASE}/key/connect", headers=headers, json=body)


async def _reconnect(
    client: AsyncClient, headers: dict[str, str], connection_id: str, **changes: str
) -> httpx.Response:
    body = {"credentials": {**FIELDS, "secret_access_key": NEW_SECRET, **changes}}
    return await client.put(f"{BASE}/{connection_id}/key", headers=headers, json=body)


async def _credentials(session: AsyncSession) -> list[dict[str, Any]]:
    rows = await session.scalars(select(ConnectorCredential).order_by(ConnectorCredential.version))
    return [CredentialVault().decrypt(row) for row in rows]


async def _count(session: AsyncSession, model: Any) -> int:
    return int(await session.scalar(select(func.count()).select_from(model)) or 0)


async def _database_text(session: AsyncSession) -> str:
    tables = (
        "connector_connections",
        "connector_credentials",
        "connector_sync_jobs",
        "audit_logs",
    )
    return "".join(
        [str((await session.execute(text(f"SELECT * FROM {name}"))).all()) for name in tables]
    )


async def _actions(session: AsyncSession) -> list[tuple[str, dict[str, Any]]]:
    rows = await session.scalars(select(AuditLog).where(AuditLog.action.like("connector.key.%")))
    return [(row.action, row.metadata_json) for row in rows]


async def test_connect_then_reconnect(
    cov_client: AsyncClient, db_session: AsyncSession, aws: Aws, caplog: pytest.LogCaptureFixture
) -> None:
    user, org, headers = await seed_principal(db_session, OrganizationRole.admin)
    with capture_logs() as events, caplog.at_level(logging.DEBUG):
        made = await _connect(
            cov_client, headers, display_name="Handbook", config={"prefix": "handbook"}
        )
        assert made.status_code == 201, made.text
        assert aws.asked[0].url.params["prefix"] == "handbook/"
        connection_id = made.json()["id"]
        [first] = await _credentials(db_session)
        assert first["service_account_json"] == FIELDS and first["prefix"] == "handbook"

        connection = await db_session.get_one(ConnectorConnection, UUID(connection_id))
        assert (connection.organization_id, connection.created_by_user_id) == (org.id, user.id)
        assert (connection.display_name, connection.status) == ("Handbook", "active")
        [job] = (await db_session.scalars(select(ConnectorSyncJob))).all()
        assert job.connection_id == connection.id and not full_pass_requested(job)

        again = await _reconnect(cov_client, headers, connection_id, bucket="another-bucket")
        assert again.status_code == 200, again.text
    second = (await _credentials(db_session))[-1]
    assert second["service_account_json"]["secret_access_key"] == NEW_SECRET
    assert second["prefix"] == "handbook", "signing in again keeps the settings"
    assert aws.asked[1].url.host.startswith("another-bucket.")
    assert aws.asked[1].url.params["prefix"] == "handbook/"
    await db_session.refresh(job)
    assert full_pass_requested(job) and await _count(db_session, ConnectorSyncJob) == 1

    provider = {"provider_key": "amazon_s3"}
    assert await _actions(db_session) == [
        ("connector.key.connected", provider),
        ("connector.key.reconnected", provider),
    ]
    everything = made.text + again.text + await _database_text(db_session)
    everything += f"{events}{caplog.text}"
    assert SECRET not in everything and NEW_SECRET not in everything
    assert FIELDS["access_key_id"] not in everything


async def test_another_organization_cannot_reconnect(
    cov_client: AsyncClient, db_session: AsyncSession, aws: Aws
) -> None:
    _, _, ours = await seed_principal(db_session, OrganizationRole.admin)
    _, _, theirs = await seed_principal(db_session, OrganizationRole.owner)
    connection_id = (await _connect(cov_client, ours)).json()["id"]
    asked = len(aws.asked)
    for target in (connection_id, str(uuid4())):
        answer = await _reconnect(cov_client, theirs, target)
        assert answer.status_code == 404
        assert answer.json()["detail"]["code"] == "connection_not_found"
    assert len(aws.asked) == asked, "nothing is tried for a foreign connection"
    listed = await cov_client.get(f"{BASE}/connections", headers=theirs)
    assert listed.json()["items"] == []
    # The test shares one session, which shows the rows of the organization that asked last.
    listed = await cov_client.get(f"{BASE}/connections", headers=ours)
    assert [item["id"] for item in listed.json()["items"]] == [connection_id]
    [credential] = await _credentials(db_session)
    assert credential["service_account_json"] == FIELDS


@pytest.mark.parametrize("role", [OrganizationRole.member, OrganizationRole.viewer])
async def test_other_roles_are_refused(
    cov_client: AsyncClient, db_session: AsyncSession, aws: Aws, role: OrganizationRole
) -> None:
    _, org, admin = await seed_principal(db_session, OrganizationRole.admin)
    connection_id = (await _connect(cov_client, admin)).json()["id"]
    _, headers = await seed_user(db_session, org, role)
    asked = len(aws.asked)
    assert (await _connect(cov_client, headers)).status_code == 403
    assert (await _reconnect(cov_client, headers, connection_id)).status_code == 403
    assert (await cov_client.post(f"{BASE}/key/connect", json={})).status_code == 401
    assert len(aws.asked) == asked and await _count(db_session, ConnectorCredential) == 1


def test_routes_have_the_connector_rate_limit() -> None:
    names = [getattr(d.dependency, "__qualname__", "") for d in router.dependencies]
    assert any("enforce_rate_limit" in name for name in names)
    assert "_require_connector_platform_enabled" in names


@pytest.mark.parametrize(
    ("fields", "said"),
    [
        ({**FIELDS, "endpoint": SECRET}, "There is a field this source does not have."),
        ({**FIELDS, SECRET: "x"}, "There is a field this source does not have."),
        ({**FIELDS, "secret_access_key": " "}, "Secret access key: a value is needed."),
        ({"secret_access_key": SECRET}, "Access key ID: a value is needed."),
        ({**FIELDS, "bucket": f"{SECRET}/x"}, "Bucket: this is not a valid value."),
        ({**FIELDS, "secret_access_key": SECRET * 20}, "Secret access key: this is not a valid"),
    ],
)
async def test_fields_are_checked_before_the_provider_is_asked(
    cov_client: AsyncClient, db_session: AsyncSession, aws: Aws, fields: dict[str, str], said: str
) -> None:
    _, _, headers = await seed_principal(db_session)
    answer = await _connect(cov_client, headers, fields=fields)
    assert answer.status_code == 422
    assert answer.json()["detail"]["code"] == "fields_not_valid"
    assert said in answer.json()["detail"]["message"]
    assert SECRET not in answer.text
    assert aws.asked == [] and await _count(db_session, ConnectorConnection) == 0


@pytest.mark.parametrize(
    ("body", "place"),
    [
        ({"credentials": FIELDS}, ["body", "provider_key"]),
        ({"provider_key": "amazon_s3", "credentials": SECRET}, ["body", "credentials"]),
        ({"provider_key": "amazon_s3", "credentials": {SECRET: 7}}, ["body", "credentials"]),
        ({"provider_key": "amazon_s3", "credentials": FIELDS, SECRET: SECRET}, ["body"]),
        ({"provider_key": "amazon_s3", "credentials": FIELDS, "config": SECRET}, None),
        ([SECRET], ["body"]),
        (f'{{"credentials": "{SECRET}"', ["body"]),
    ],
)
async def test_validation_errors_do_not_repeat_the_body(
    cov_client: AsyncClient,
    db_session: AsyncSession,
    caplog: pytest.LogCaptureFixture,
    body: Any,
    place: list[str] | None,
) -> None:
    _, _, headers = await seed_principal(db_session)
    sent: dict[str, Any] = {"content": body} if isinstance(body, str) else {"json": body}
    with capture_logs() as events, caplog.at_level(logging.DEBUG):
        answer = await cov_client.post(
            f"{BASE}/key/connect", headers={**headers, "Content-Type": "application/json"}, **sent
        )
    assert answer.status_code == 422
    assert SECRET not in f"{answer.text}{events}{caplog.text}"
    [error] = answer.json()["detail"]
    assert set(error) == {"type", "loc", "msg"}
    assert error["loc"] == (place or ["body", "config"])


@pytest.mark.parametrize(
    ("reply", "status", "code"),
    [
        (_error(403, "InvalidAccessKeyId"), 422, "key_refused"),
        (_error(403, "AccessDenied"), 422, "key_not_allowed"),
        (_error(503, "SlowDown"), 429, "source_busy"),
        (_error(500, "InternalError"), 502, "source_unavailable"),
    ],
)
async def test_a_key_that_does_not_work_is_not_stored(
    cov_client: AsyncClient,
    db_session: AsyncSession,
    aws: Aws,
    reply: Answer,
    status: int,
    code: str,
) -> None:
    _, _, headers = await seed_principal(db_session)
    connection_id = (await _connect(cov_client, headers)).json()["id"]
    aws.answer = reply
    for answer in (
        await _connect(cov_client, headers),
        await _reconnect(cov_client, headers, connection_id),
    ):
        assert (answer.status_code, answer.json()["detail"]["code"]) == (status, code)
        assert answer.json()["error"]["code"] == code and answer.json()["error"]["message"]
        assert answer.headers.get("retry-after") == ("60" if status == 429 else None)
        assert SECRET not in answer.text and NEW_SECRET not in answer.text
    assert await _count(db_session, ConnectorConnection) == 1
    [credential] = await _credentials(db_session)
    assert credential["service_account_json"] == FIELDS, "the old key keeps working"
    assert (await _actions(db_session))[1:] == [
        ("connector.key.connect_failed", {"provider_key": "amazon_s3", "reason": code})
    ] * 2


async def test_a_silent_provider_is_not_waited_for(
    cov_client: AsyncClient, db_session: AsyncSession, aws: Aws, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, _, headers = await seed_principal(db_session)
    monkeypatch.setattr(settings, "connector_check_timeout_seconds", 0.05)
    aws.answer = lambda _: asyncio.sleep(30)
    answer = await _connect(cov_client, headers)
    assert (answer.status_code, answer.json()["detail"]["code"]) == (502, "source_unavailable")


async def test_what_cannot_be_connected_with_a_key(
    cov_client: AsyncClient, db_session: AsyncSession, aws: Aws
) -> None:
    _, _, headers = await seed_principal(db_session)
    foreign = Collection(organization_id=(await seed_org(db_session)).id, name="Theirs")
    db_session.add(foreign)
    await db_session.commit()
    for changes, status, code in (
        ({"provider_key": "nothing"}, 404, "provider_not_found"),
        ({"provider_key": "github"}, 422, "no_key_sign_in"),
        ({"config": {"max_file_size_mb": 1000}}, 422, "settings_not_valid"),
        ({"config": {"secret_access_key": SECRET}}, 422, "settings_not_valid"),
        ({"collection_id": str(foreign.id)}, 404, "collection_not_found"),
    ):
        answer = await _connect(cov_client, headers, **changes)
        assert (answer.status_code, answer.json()["detail"]["code"]) == (status, code)
        assert SECRET not in answer.text
    assert aws.asked == []


async def test_connections_without_sign_in_take_no_key(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, _, headers = await seed_principal(db_session)
    answer = await cov_client.post(
        f"{BASE}/connections",
        headers=headers,
        json={"provider_key": "amazon_s3", "display_name": "Files", "config": FIELDS},
    )
    assert answer.status_code == 400
    assert "needs a key" in answer.json()["detail"] and SECRET not in answer.text
    assert await _count(db_session, ConnectorConnection) == 0


async def test_refresh_does_not_break_a_working_key(
    cov_client: AsyncClient, db_session: AsyncSession, aws: Aws
) -> None:
    _, _, headers = await seed_principal(db_session)
    connection_id = (await _connect(cov_client, headers)).json()["id"]
    answer = await cov_client.post(f"{BASE}/{connection_id}/refresh", headers=headers)
    assert answer.status_code == 409 and "enter the key again" in answer.json()["detail"]
    connection = await db_session.get_one(ConnectorConnection, UUID(connection_id))
    credential = await db_session.scalar(select(ConnectorCredential))
    assert credential is not None
    assert (connection.status, credential.status) == ("active", "active")


async def test_catalog_names_the_fields(cov_client: AsyncClient, db_session: AsyncSession) -> None:
    _, _, headers = await seed_principal(db_session)
    provider = (await cov_client.get(f"{BASE}/providers/amazon_s3", headers=headers)).json()
    fields = {field["name"]: field["secret"] for field in provider["sign_in"]["fields"]}
    assert fields == {
        "access_key_id": False,
        "secret_access_key": True,
        "region": False,
        "bucket": False,
    }
    assert provider["is_prepared"] and provider["sign_in"]["settings"] == ["prefix"]
    assert "s3:GetObject" in provider["sign_in"]["policy"]
    other = (await cov_client.get(f"{BASE}/providers/github", headers=headers)).json()
    assert other["sign_in"] is None


# -- any provider ---------------------------------------------------------------------------------


def _registration(
    auth_type: ConnectorAuthType = ConnectorAuthType.api_token, **changes: Any
) -> ProviderRegistration:
    token = SignInField(name="api_token", title="Token", secret=True)
    return ProviderRegistration(
        **{
            "key": "demo",
            "display_name": "Demo",
            "capabilities": ProviderCapabilities(auth_type=auth_type),
            "sign_in": ProviderKeySignIn(fields=(token,), instruction="Make a token."),
            **changes,
        }
    )


class _Provider(FakeProviderAdapter):
    def __init__(self, during: Callable[[], Any] | None = None) -> None:
        super().__init__()
        self.during = during
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def list_items(self, **kwargs: Any) -> ItemPage:
        self.calls.append(("list", kwargs["decrypted_credential"]))
        if self.during is not None:
            await self.during()
        return ItemPage(items=[])

    async def discover_sources(self, **kwargs: Any) -> SourcePage:
        self.calls.append(("sources", kwargs["decrypted_credential"]))
        return SourcePage()


def _service(registration: ProviderRegistration, adapter: _Provider) -> KeySignInService:
    providers, adapters = ProviderRegistry(), SyncAdapterRegistry()
    providers.register(registration)
    adapters.register(registration.key, adapter)
    service = KeySignInService(
        setup=ConnectorSetupService(provider_registry=providers, adapter_registry=adapters),
        planner=ConnectorSyncEngine().planner,
    )
    service.platform_service.provider_registry = providers
    return service


async def _ids(session: AsyncSession) -> dict[str, UUID]:
    user, org, _ = await seed_principal(session)
    return {"organization_id": org.id, "user_id": user.id}


TOKEN = {"api_token": SecretStr(SECRET)}


async def test_token_of_a_provider_with_a_list_to_choose_from(db_session: AsyncSession) -> None:
    schema = {"type": "object", "properties": {"rooms": {"type": "array", "title": "Rooms"}}}
    adapter = _Provider()
    service = _service(_registration(config_schema=schema, source_field="rooms"), adapter)
    ids = await _ids(db_session)
    connection = await service.connect(
        db_session, provider_key=" DEMO ", credentials=TOKEN, config={}, **ids
    )
    assert connection.display_name == "Demo"
    [(call, credential)] = adapter.calls
    assert call == "sources" and credential["api_token"] == SECRET
    assert credential["connection_scope"].startswith("sign-in:")
    [stored] = await _credentials(db_session)
    assert stored["api_token"] == SECRET
    assert not await service.setup.is_complete(
        db_session, organization_id=ids["organization_id"], connection_id=connection.id
    )


@pytest.mark.parametrize("auth_type", [ConnectorAuthType.api_token, "service_account"])
async def test_a_key_repeated_by_the_provider_is_not_shown(
    db_session: AsyncSession, auth_type: ConnectorAuthType
) -> None:
    async def refuse() -> None:
        raise ConnectorAuthError(f"the key {SECRET} is wrong")

    registration = _registration(ConnectorAuthType(auth_type))
    service = _service(registration, _Provider(refuse))
    with pytest.raises(KeySignInError) as raised:
        await service.connect(
            db_session, provider_key="demo", credentials=TOKEN, config={}, **await _ids(db_session)
        )
    assert raised.value.code == "key_refused"
    assert str(raised.value) == "The source did not accept the key."


async def test_an_unexpected_error_has_a_plain_code(db_session: AsyncSession) -> None:
    async def fail() -> None:
        raise RuntimeError(SECRET)

    service = _service(_registration(), _Provider(fail))
    with pytest.raises(KeySignInError) as raised:
        await service.connect(
            db_session, provider_key="demo", credentials=TOKEN, config={}, **await _ids(db_session)
        )
    assert raised.value.code == "key_check_failed" and SECRET not in str(raised.value)


async def test_reconnect_without_a_credential_and_after_a_deletion(
    db_session: AsyncSession,
) -> None:
    adapter = _Provider()
    service = _service(_registration(), adapter)
    ids = await _ids(db_session)
    connection = await service.platform_service.create_connection(
        db_session,
        organization_id=ids["organization_id"],
        provider_key="demo",
        display_name="Demo",
    )
    await db_session.commit()
    target = {"connection_id": connection.id, "credentials": TOKEN}
    await service.reconnect(db_session, **target, **ids)
    await db_session.commit()
    assert [row["api_token"] for row in await _credentials(db_session)] == [SECRET]

    async def delete() -> None:
        await service.platform_service.repository.delete_connection(
            db_session, connection_id=connection.id
        )

    adapter.during = delete
    with pytest.raises(KeySignInError, match="Connection not found"):
        await service.reconnect(db_session, **target, **ids)


async def test_no_schedule_before_something_is_chosen(
    cov_client: AsyncClient, db_session: AsyncSession, aws: Aws, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def incomplete(*_: Any, **__: Any) -> bool:
        return False

    monkeypatch.setattr(connectors_http._setup_service, "is_complete", incomplete)
    _, _, headers = await seed_principal(db_session)
    assert (await _connect(cov_client, headers)).status_code == 201
    assert await _count(db_session, ConnectorSyncJob) == 0


def test_declarations_that_cannot_work() -> None:
    token = SignInField(name="api_token", title="Token", secret=True)
    site = SignInField(name="site", title="Site")
    with pytest.raises(ValueError, match="different names"):
        ProviderKeySignIn(fields=(token, token), instruction="x")
    with pytest.raises(ValueError, match="needs a secret field"):
        ProviderKeySignIn(fields=(site,), instruction="x")
    with pytest.raises(ValueError, match="one without has none"):
        ProviderKeySignIn(fields=(token,), instruction="x", needs_secret=False)
    assert ProviderKeySignIn(fields=(site,), instruction="x", needs_secret=False).fields == (site,)
    with pytest.raises(ValueError, match="no regular expression"):
        SignInField(name="site", title="Site", pattern="(")
    two = ProviderKeySignIn(fields=(token, site), instruction="x")
    with pytest.raises(ValueError, match="one sign-in field"):
        _registration(sign_in=two)
    assert _registration(ConnectorAuthType.service_account, sign_in=two).sign_in == two
    with pytest.raises(ValueError, match="auth types api_token"):
        _registration(ConnectorAuthType.oauth2)
    unknown = ProviderKeySignIn(fields=(token,), settings=("folder",), instruction="x")
    with pytest.raises(ValueError, match="properties of config_schema"):
        _registration(sign_in=unknown)


def test_a_provider_without_declared_fields_is_not_offered() -> None:
    def prepared(auth_type: ConnectorAuthType) -> bool:
        return connectors_http._is_prepared(
            SimpleNamespace(  # type: ignore[arg-type]
                oauth=None, sign_in=None, capabilities=SimpleNamespace(auth_type=auth_type)
            )
        )

    assert prepared(ConnectorAuthType.none)
    assert not prepared(ConnectorAuthType.api_token) and not prepared(ConnectorAuthType.basic)
