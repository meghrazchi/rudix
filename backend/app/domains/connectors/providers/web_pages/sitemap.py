"""Pure functions: sitemap files (https://www.sitemaps.org/protocol.html)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time

from app.domains.connectors.providers.web_pages.client import UnreadableAnswerError, unpacked
from app.domains.sso.services.saml_io import parse_untrusted_xml

MAX_SITEMAP_BYTES = 10 * 1024 * 1024
_GZIP = b"\x1f\x8b"


@dataclass(frozen=True)
class SitemapFile:
    # An index names other sitemaps, everything else names pages.
    is_index: bool
    # (address as written, lastmod as written)
    entries: tuple[tuple[str, str], ...]


def parse_sitemap(body: bytes) -> SitemapFile:
    """The entries in their order. Anything but a whole sitemap raises: a part of a list would
    look like removed pages."""
    if body.startswith(_GZIP):
        body = unpacked(body, MAX_SITEMAP_BYTES)
    try:
        # No document type, no entities, no network.
        root = parse_untrusted_xml(body.strip())
    except ValueError as exc:
        raise UnreadableAnswerError("This is not a sitemap") from exc
    kind = _name(root)
    if kind not in ("urlset", "sitemapindex"):
        raise UnreadableAnswerError("This is not a sitemap")
    wanted = "url" if kind == "urlset" else "sitemap"
    entries = []
    for entry in root:
        if _name(entry) != wanted:
            continue
        fields = {_name(child): (child.text or "").strip() for child in entry}
        if fields.get("loc"):
            entries.append((fields["loc"], fields.get("lastmod", "")))
    return SitemapFile(kind == "sitemapindex", tuple(entries))


def _name(element: object) -> str:
    """The tag without its namespace; ``loc`` of an image is one level deeper."""
    return str(getattr(element, "tag", "")).rpartition("}")[2]


def moment(value: str) -> datetime | None:
    """A W3C date or time; a date alone means its first second."""
    try:
        if len(value) == 10:
            return datetime.combine(date.fromisoformat(value), time(), UTC)
        found = datetime.fromisoformat(value)
        return (found if found.tzinfo else found.replace(tzinfo=UTC)).astimezone(UTC)
    except (ValueError, OverflowError):
        return None
