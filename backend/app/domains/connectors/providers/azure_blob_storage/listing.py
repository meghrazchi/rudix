"""Pure functions: the XML answers of Azure Blob Storage.

https://learn.microsoft.com/en-us/rest/api/storageservices/list-blobs
"""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import unquote
from xml.etree import ElementTree

from app.domains.connectors.services.provider_adapter import ConnectorProviderUnavailableError


@dataclass(frozen=True)
class Blob:
    name: str
    # None when Azure does not say it; the download has a limit of its own.
    size: int | None = None
    etag: str = ""
    last_modified: str = ""
    # A file that can be read: no folder entry, old version, snapshot, or deleted file, not in
    # the archive tier, and not encrypted with a key that only the customer has.
    readable: bool = True


@dataclass(frozen=True)
class Listing:
    blobs: tuple[Blob, ...]
    # None on the last page only.
    marker: str | None


def parse_xml(body: bytes) -> ElementTree.Element | None:
    """The root element, or None when this is no answer of Azure Storage."""
    try:
        # Azure puts a byte order mark in front.
        text = body.decode("utf-8-sig")
        # It never sends a document type; without one there are no entities to expand.
        if "<!DOCTYPE" in text:
            return None
        return ElementTree.fromstring(text)
    except (UnicodeDecodeError, ElementTree.ParseError):
        return None


def parse_blobs(body: bytes, *, container: str, prefix: str) -> Listing:
    """One page. Anything incomplete raises: a short list would remove documents."""
    root, entries, marker = _page(body, "Blobs")
    if root.get("ContainerName") != container or (root.findtext("Prefix") or "") != prefix:
        raise ConnectorProviderUnavailableError("Azure sent another list than asked for")
    return Listing(tuple(_blob(entry) for entry in entries.findall("Blob")), marker)


def parse_containers(body: bytes) -> tuple[list[str], str | None]:
    _, entries, marker = _page(body, "Containers")
    return [_name(entry) for entry in entries.findall("Container")], marker


def _page(body: bytes, kind: str) -> tuple[ElementTree.Element, ElementTree.Element, str | None]:
    root = parse_xml(body)
    if root is None or root.tag != "EnumerationResults":
        raise ConnectorProviderUnavailableError("Azure Blob Storage sent an unreadable answer")
    entries, marker = root.find(kind), root.find("NextMarker")
    # The marker is always there, and empty on the last page.
    if entries is None or marker is None:
        raise ConnectorProviderUnavailableError("Azure Blob Storage sent an incomplete list")
    return root, entries, marker.text or None


def _name(entry: ElementTree.Element) -> str:
    element = entry.find("Name")
    name = element.text if element is not None else None
    if element is None or not name:
        raise ConnectorProviderUnavailableError("Azure Blob Storage sent an entry without a name")
    # Only names that XML cannot carry are encoded.
    return unquote(name) if element.get("Encoded") == "true" else name


def _blob(entry: ElementTree.Element) -> Blob:
    def told(field: str) -> str:
        return entry.findtext(f"Properties/{field}") or ""

    size = told("Content-Length")
    return Blob(
        name=_name(entry),
        size=int(size) if size.isdecimal() else None,
        etag=told("Etag").strip('"'),
        last_modified=told("Last-Modified"),
        # Snapshots, versions, and deleted files are not asked for; should one be sent anyway,
        # it must not take the place of the current file.
        readable=not (
            told("ResourceType") == "directory"
            or told("AccessTier") == "Archive"
            or told("CustomerProvidedKeySha256")
            or entry.findtext("Snapshot")
            or entry.findtext("Deleted") == "true"
            or entry.findtext("IsCurrentVersion") == "false"
        ),
    )
