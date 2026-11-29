from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from app.domains.connectors.providers.microsoft_sharepoint_onedrive import normalizer as mod
from app.domains.connectors.providers.microsoft_sharepoint_onedrive.normalizer import (
    normalize_discovered_drive,
    normalize_discovered_folder,
    normalize_discovered_site,
    normalize_drive_item,
)
from app.models.enums import ExternalItemType, ExternalItemVisibility


def _normalize(item: dict, *, site_id: str | None = None, permissions: list | None = None):  # type: ignore[no-untyped-def]
    return normalize_drive_item(
        item,
        organization_id=uuid4(),
        connection_id=uuid4(),
        external_source_id=None,
        sync_version=3,
        site_id=site_id,
        drive_id="d1",
        permissions=permissions,
    )


def test_parse_datetime_variants() -> None:
    assert mod._parse_datetime("2026-01-02T03:04:05Z") == datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
    assert mod._parse_datetime("2026-01-02T03:04:05") == datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
    assert mod._parse_datetime("2026-01-02T05:04:05+02:00") == datetime(
        2026, 1, 2, 3, 4, 5, tzinfo=UTC
    )
    now = datetime.now(UTC)
    assert mod._parse_datetime("nope") >= now
    assert mod._parse_datetime(None) >= now


def test_id_and_path_helpers() -> None:
    assert mod._composite_scope_id("folder", " d ", "", "f") == "folder:d:f"
    assert mod._parent_id("d", None) is None
    assert mod._parent_id("d", {"id": " "}) is None
    assert mod._parent_id("d", {"id": "p"}) == "item:d:p"
    assert mod._root_id("s1", "d1") == "site:s1"
    assert mod._root_id(None, "d1") == "drive:d1"
    rel = mod._relative_folder_path
    assert rel({}) is None
    assert rel({"parentReference": {"path": "/drives/d/root:/Docs/Sub/"}}) == "Docs/Sub"
    assert rel({"parentReference": {"path": "/plain/path/"}}) == "plain/path"
    assert rel({"parentReference": {"path": "/"}}) is None


def test_root_level_items_have_no_folder_path() -> None:
    assert mod._relative_folder_path({"parentReference": {"path": "/drives/d/root:"}}) is None
    assert mod._relative_folder_path({"parentReference": {"path": "/drive/root:"}}) is None
    assert mod._relative_folder_path({"parentReference": {"path": "/drives/d/root:/"}}) is None
    assert mod._relative_folder_path({"parentReference": {"path": "/drives/d/root:/Top"}}) == "Top"


def test_normalize_file_item_with_permissions_is_restricted() -> None:
    perms = [{"id": "p1", "roles": ["read"]}]
    item = _normalize(
        {
            "id": "f1",
            "name": "Plan.pdf",
            "webUrl": "https://contoso.sharepoint.com/Plan.pdf",
            "size": 10,
            "eTag": "e",
            "file": {"mimeType": "application/pdf"},
            "parentReference": {"id": "root", "path": "/drives/d1/root:/Shared"},
            "lastModifiedDateTime": "2026-02-01T00:00:00Z",
            "createdBy": {"user": {"displayName": "Ann"}},
        },
        site_id="s1",
        permissions=perms,
    )
    assert item.item_type == ExternalItemType.cloud_file
    assert item.provider_item_id == "item:d1:f1" and item.provider_parent_id == "item:d1:root"
    assert item.root_provider_item_id == "site:s1"
    assert item.visibility == ExternalItemVisibility.restricted and item.acl_hash
    assert item.permissions == {
        "entries": perms,
        "source_permission_count": 1,
        "item_id": "f1",
    }
    assert item.mime_type == "application/pdf" and item.sync_version == 3
    assert item.updated_at == datetime(2026, 2, 1, tzinfo=UTC)


def test_normalize_folder_without_permissions_and_hash_changes() -> None:
    raw = {"id": "fo1", "folder": {"childCount": 2}, "lastModifiedDateTime": "2026-02-01T00:00:00Z"}
    first = _normalize(raw)
    assert first.item_type == ExternalItemType.folder
    assert first.title == "fo1"  # falls back to the id when the name is missing
    assert first.source_url == "https://graph.microsoft.com/v1.0/drives/d1/items/fo1"
    assert first.visibility == ExternalItemVisibility.org_wide and first.acl_hash is None
    assert first.root_provider_item_id == "drive:d1" and first.provider_parent_id is None
    renamed = _normalize({**raw, "name": "New name"})
    assert renamed.content_hash != first.content_hash
    assert _normalize(raw).content_hash == first.content_hash


def test_normalize_requires_id() -> None:
    with pytest.raises(ValueError, match="missing an id"):
        _normalize({"name": "no id"})


def test_discovery_normalizers() -> None:
    site = normalize_discovered_site(
        {
            "id": "s1",
            "displayName": "Eng",
            "webUrl": "https://x/sites/eng",
            "siteCollection": {"hostname": "x"},
        }
    )
    assert site["provider_source_id"] == "site:s1" and site["name"] == "Eng"
    assert site["metadata"]["hostname"] == "x" and site["source_type"] == "site"
    assert normalize_discovered_site({"id": "s2"})["name"] == "s2"

    lib = normalize_discovered_drive(
        {"id": "d1", "name": "Docs", "driveType": "documentLibrary"}, site_id="s1"
    )
    assert lib["source_type"] == "library" and lib["parent_provider_source_id"] == "site:s1"
    personal = normalize_discovered_drive({"id": "d2", "owner": {"user": {"displayName": "Bo"}}})
    assert personal["source_type"] == "drive" and personal["parent_provider_source_id"] is None
    assert personal["metadata"]["owner"] == "Bo" and personal["metadata"]["drive_type"] == "drive"

    folder = normalize_discovered_folder(
        {"id": "fo", "name": "Reports", "parentReference": {"path": "/drives/d1/root:/A"}},
        drive_id="d1",
        parent_provider_source_id="drive:d1",
    )
    assert folder["provider_source_id"] == "folder:d1:fo"
    assert folder["metadata"]["path"] == "A" and folder["metadata"]["folder_id"] == "item:d1:fo"
    assert folder["parent_provider_source_id"] == "drive:d1"
