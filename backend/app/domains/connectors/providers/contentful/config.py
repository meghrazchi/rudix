"""The connection's Contentful sign-in values and settings, validated before they are used."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from app.domains.connectors.sdk.content_hash import hash_dict
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorPermissionError,
)

SPACE_PATTERN = "[A-Za-z0-9]{1,64}"
ENVIRONMENT_PATTERN = "[A-Za-z0-9][A-Za-z0-9._-]{0,63}"
REGION_PATTERN = "us|eu"
TOKEN_PATTERN = "[A-Za-z0-9_.~-]{10,256}"
ID_PATTERN = "[A-Za-z0-9._-]{1,64}"
LOCALE_PATTERN = r"\*|[A-Za-z]{2,3}(-[A-Za-z0-9]{1,8}){0,3}|"

API_HOSTS = {"us": "cdn.contentful.com", "eu": "cdn.eu.contentful.com"}
APP_HOSTS = {"us": "app.contentful.com", "eu": "app.eu.contentful.com"}
# Where files are served; the ".secure." hosts of embargoed assets are left out on purpose.
_FILE_KINDS = ("assets", "downloads", "images", "videos")
FILE_HOSTS = {
    "us": frozenset(f"{kind}.ctfassets.net" for kind in _FILE_KINDS),
    "eu": frozenset(f"{kind}.eu.ctfassets.net" for kind in _FILE_KINDS),
}

MIME_TYPES: Mapping[str, str] = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "txt": "text/plain",
    "md": "text/plain",
    "csv": "text/csv",
    "json": "application/json",
}
DEFAULT_FILE_TYPES = ("pdf", "docx", "txt")
DEFAULT_MAX_MB = 25
MAX_MB = 100
MAX_TYPES = 100
DEFAULT_LINK_DEPTH = 1
MAX_LINK_DEPTH = 3


@dataclass(frozen=True)
class Account:
    """One environment of one space, and the key that reads it."""

    space: str
    environment: str
    region: str
    token: str

    def app_url(self, path: str) -> str:
        base = f"https://{APP_HOSTS[self.region]}/spaces/{self.space}"
        return f"{base}/environments/{self.environment}/{path}"


@dataclass(frozen=True)
class Settings:
    content_types: tuple[str, ...]
    # Linked entries of these types are written out; of any other type only the title. It is the
    # whole choice, also when one run lists a single type, so that a download writes the same.
    linked_types: frozenset[str]
    locale: str
    include_assets: bool
    file_types: frozenset[str]
    max_bytes: int
    link_depth: int
    open_to_all: bool

    def mime_for(self, name: str) -> str | None:
        """The MIME type of an allowed file name, else None."""
        stem, dot, extension = name.rpartition(".")
        extension = extension.lower()
        return MIME_TYPES[extension] if stem and dot and extension in self.file_types else None

    def fingerprint(self, account: Account) -> str:
        """A cursor is only good for the space and the settings it was made with."""
        return hash_dict(
            [
                account.space,
                account.environment,
                account.region,
                self.content_types,
                sorted(self.linked_types),
                self.locale,
                self.include_assets,
                sorted(self.file_types),
                self.max_bytes,
                self.link_depth,
                self.open_to_all,
            ]
        )[:16]


def parse_account(credential: Mapping[str, Any]) -> Account:
    given = credential.get("service_account_json")
    values = given if isinstance(given, Mapping) else {}
    found = {
        name: str(values.get(name) or "").strip()
        for name in ("space_id", "environment_id", "region", "access_token")
    }
    patterns = (SPACE_PATTERN, ENVIRONMENT_PATTERN, REGION_PATTERN, TOKEN_PATTERN)
    if not all(
        re.fullmatch(pattern, value)
        for pattern, value in zip(patterns, found.values(), strict=True)
    ):
        raise ConnectorAuthError("The Contentful sign-in is missing or not valid. Connect again.")
    return Account(*found.values())


def parse_settings(credential: Mapping[str, Any], *, source_id: str | None = None) -> Settings:
    """A bad value fails the run: dropping it would change what is synced without a word."""
    chosen = [source_id] if source_id else credential.get("content_type_ids") or []
    if not isinstance(chosen, list) or not all(
        re.fullmatch(ID_PATTERN, str(value)) for value in chosen
    ):
        raise ConnectorPermissionError("The chosen Contentful content types are not valid.")
    if len(chosen) > MAX_TYPES:
        raise ConnectorPermissionError(f"Choose at most {MAX_TYPES} Contentful content types.")
    locale = str(credential.get("locale") or "").strip()
    if not re.fullmatch(LOCALE_PATTERN, locale):
        raise ConnectorPermissionError(
            "Give one Contentful language code such as de-DE, * for all, or nothing."
        )
    types = credential.get("file_types") or list(DEFAULT_FILE_TYPES)
    if not isinstance(types, list) or any(str(name).lower() not in MIME_TYPES for name in types):
        raise ConnectorPermissionError("The Contentful file types are not valid.")
    megabytes = credential.get("max_file_size_mb") or DEFAULT_MAX_MB
    if not isinstance(megabytes, int) or not 1 <= megabytes <= MAX_MB:
        raise ConnectorPermissionError("The largest Contentful file size is not valid.")
    depth = credential.get("link_depth")
    depth = DEFAULT_LINK_DEPTH if depth is None else depth
    if not isinstance(depth, int) or not 0 <= depth <= MAX_LINK_DEPTH:
        raise ConnectorPermissionError("The depth of linked Contentful entries is not valid.")
    every = credential.get("content_type_ids")
    return Settings(
        content_types=tuple(sorted({str(value) for value in chosen})),
        linked_types=frozenset(str(value) for value in every if value)
        if isinstance(every, list)
        else frozenset(),
        locale=locale,
        include_assets=credential.get("include_assets") is True,
        file_types=frozenset(str(name).lower() for name in types),
        max_bytes=megabytes * 1024 * 1024,
        link_depth=depth,
        open_to_all=credential.get("open_to_all_members") is True,
    )


def require_types(settings: Settings) -> Settings:
    if not settings.content_types:
        raise ConnectorPermissionError("Choose at least one Contentful content type to sync.")
    return settings
