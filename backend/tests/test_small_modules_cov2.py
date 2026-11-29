"""Coverage round 2: constructor shims, SCIM paths, feature flags and chunk signals."""

from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.admin.services import feature_flag_service as flags
from app.domains.analytics.schemas.analytics import AnalyticsEventIngestRequest
from app.domains.documents.chunking.selector import compute_document_signals
from app.domains.scim.services import scim_patch
from app.domains.scim.services.scim_service import SCIMService
from app.domains.service_accounts.repositories.service_accounts import ServiceAccountsRepository
from app.models.collection import Collection
from app.models.document import Document
from app.models.organization import Organization


@pytest.mark.parametrize(
    ("kwargs", "file_type"),
    [
        ({"original_filename": "Report.DOCX"}, "pdf"),  # extension check is case sensitive
        ({"filename": "a.docx"}, "docx"),
        ({"filename": "a", "mime_type": "application/vnd.x.wordprocessingml.document"}, "docx"),
        ({"filename": "notes.txt"}, "txt"),
        ({"filename": "a", "mime_type": "text/markdown"}, "txt"),
        ({"filename": "x.pdf"}, "pdf"),
        ({"filename": "x", "mime_type": "application/pdf"}, "pdf"),
        ({"filename": "x"}, "pdf"),
        ({"filename": "x.txt", "file_type": "docx"}, "docx"),
    ],
)
def test_document_constructor_infers_file_type(kwargs: dict[str, str], file_type: str) -> None:
    document = Document(**kwargs)
    assert document.file_type == file_type
    assert document.storage_bucket == "documents"


def test_document_constructor_maps_legacy_arguments() -> None:
    document = Document(
        original_filename="legacy.txt",
        storage_path="uploads/legacy.txt",
        file_size=10,
        file_size_bytes=10,
    )
    assert document.filename == "legacy.txt"
    assert document.storage_object_key == "uploads/legacy.txt"
    assert document.file_type == "txt"
    assert Document(filename="f.pdf").storage_object_key == "f.pdf"


def test_collection_constructor_rejects_unknown_arguments_and_parses_uuid_strings() -> None:
    org = uuid4()
    collection = Collection(organization_id=str(org), name="C")
    assert collection.organization_id == org
    with pytest.raises(TypeError, match="'bogus' is an invalid keyword argument for Collection"):
        Collection(bogus=1)


def test_analytics_request_strips_optional_strings() -> None:
    request = AnalyticsEventIngestRequest(
        event_name="activation.first_question",
        surface="app",
        route=None,
        page_key="  home ",
        locale="   ",
    )
    assert request.route is None
    assert request.page_key == "home"
    assert request.locale is None


def test_scim_patch_accepts_core_schema_prefixed_paths() -> None:
    changes = scim_patch.interpret_patch(
        [
            {
                "op": "replace",
                "path": "URN:ietf:params:scim:schemas:core:2.0:User:displayName",
                "value": "Ada",
            }
        ]
    )
    assert changes.display_name == "Ada"
    assert scim_patch._normalise_path("urn:ietf:params:scim:schemas:core:2.0:User:userName") == (
        "userName"
    )
    assert scim_patch._normalise_path(" displayName ") == "displayName"


def test_scim_bearer_header_parsing() -> None:
    service = SCIMService()
    assert service.authenticate_scim_request(None) is None
    assert service.authenticate_scim_request("Basic abc") is None
    assert service.authenticate_scim_request("Bearer") is None
    digest = service.authenticate_scim_request("bearer  token-1 ")
    assert digest is not None and len(digest) == 64
    assert digest == service.authenticate_scim_request("Bearer token-1")


@pytest.mark.asyncio
async def test_service_account_update_applies_only_supplied_fields(
    db_session: AsyncSession,
) -> None:
    org = Organization(name="SA", slug=f"sa-{uuid4().hex[:8]}")
    db_session.add(org)
    await db_session.flush()
    repo = ServiceAccountsRepository()
    account = await repo.create_service_account(
        db_session,
        organization_id=org.id,
        name="bot",
        description=None,
        environment="production",
        scopes=["documents:read"],
        created_by_id=None,
    )
    same = await repo.update_service_account(
        db_session, account=account, name=None, description="now documented", environment=None
    )
    assert same.name == "bot" and same.description == "now documented"
    assert same.environment == "production"
    renamed = await repo.update_service_account(
        db_session, account=account, name="bot2", description=None, environment="staging"
    )
    assert (renamed.name, renamed.description, renamed.environment) == (
        "bot2",
        "now documented",
        "staging",
    )


@pytest.mark.asyncio
async def test_feature_flag_service_rejects_unknown_flags_and_resolves_env_defaults() -> None:
    service = flags.FeatureFlagService(repository=SimpleNamespace())  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="Unknown feature flag: 'nope'"):
        await service.clear_flag(None, organization_id=uuid4(), flag_name="nope")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="Unknown feature flag: 'nope'"):
        await service.set_flag(
            None,  # type: ignore[arg-type]
            organization_id=uuid4(),
            flag_name="nope",
            enabled=True,
            reason=None,
            overridden_by_user_id=None,
        )
    assert flags.resolve_flag_from_env("agents") is flags._env_default("agents")
    assert flags._env_default("not-a-flag") is False


class _Page:
    def __init__(self, text: str) -> None:
        self.page_number = 1
        self.text = text


class _Encoding:
    def encode(self, text: str) -> list[int]:
        return list(range(len(text.split())))


def test_compute_document_signals_skips_empty_pages() -> None:
    signals = compute_document_signals(
        [_Page(""), _Page("# Title\n\nSome paragraph text here.")],
        file_type="txt",
        encoding=_Encoding(),
    )
    assert signals.page_count == 2
    assert signals.total_token_count > 0
    only_empty = compute_document_signals([_Page("")], file_type="txt", encoding=_Encoding())
    assert only_empty.total_token_count == 0
