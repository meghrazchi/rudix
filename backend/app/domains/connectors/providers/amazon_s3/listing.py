"""Pure functions: the XML answers of S3."""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import unquote_plus
from xml.etree import ElementTree

from app.domains.connectors.services.provider_adapter import ConnectorProviderUnavailableError


@dataclass(frozen=True)
class S3Object:
    key: str
    size: int
    etag: str
    last_modified: str
    storage_class: str


@dataclass(frozen=True)
class Listing:
    objects: tuple[S3Object, ...]
    # None on the last page only.
    next_token: str | None


def parse_xml(body: bytes) -> ElementTree.Element | None:
    """The root element with plain tag names, or None when this is no answer of S3."""
    try:
        text = body.decode("utf-8")
        # S3 never sends a document type; without one there are no entities to expand.
        if "<!DOCTYPE" in text:
            return None
        root = ElementTree.fromstring(text)
    except (UnicodeDecodeError, ElementTree.ParseError):
        return None
    for element in root.iter():
        element.tag = element.tag.rpartition("}")[2]
    return root


def parse_listing(body: bytes, *, bucket: str, prefix: str) -> Listing:
    """One page. Anything incomplete raises: a short list would remove documents."""
    root = parse_xml(body)
    if root is None or root.tag != "ListBucketResult":
        raise ConnectorProviderUnavailableError("Amazon S3 sent an unreadable answer")
    encoded = root.findtext("EncodingType") == "url"
    # An empty ``<Prefix/>`` and a missing one are the same.
    listed = _decode(root.findtext("Prefix") or "", encoded=encoded)
    if root.findtext("Name") != bucket or listed != prefix:
        raise ConnectorProviderUnavailableError("Amazon S3 sent another list than asked for")
    truncated = root.findtext("IsTruncated")
    token = root.findtext("NextContinuationToken") or None
    if truncated not in ("true", "false") or (truncated == "true" and token is None):
        raise ConnectorProviderUnavailableError("Amazon S3 sent an incomplete list")
    return Listing(
        objects=tuple(_object(entry, encoded=encoded) for entry in root.findall("Contents")),
        next_token=token if truncated == "true" else None,
    )


def _object(entry: ElementTree.Element, *, encoded: bool) -> S3Object:
    key = _decode(entry.findtext("Key") or "", encoded=encoded)
    size = entry.findtext("Size") or ""
    if not key or not size.isdecimal():
        raise ConnectorProviderUnavailableError("Amazon S3 sent an object without name or size")
    return S3Object(
        key=key,
        size=int(size),
        etag=(entry.findtext("ETag") or "").strip('"'),
        last_modified=entry.findtext("LastModified") or "",
        storage_class=entry.findtext("StorageClass") or "",
    )


def _decode(value: str, *, encoded: bool) -> str:
    # ``encoding-type=url`` sends a space as ``+``; the AWS SDKs read it the same way.
    return unquote_plus(value) if encoded else value
