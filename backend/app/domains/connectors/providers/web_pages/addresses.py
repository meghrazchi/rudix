"""Pure functions: one form for every address, and the item id made from it.

An address that is not plainly on the chosen host is no address here: another host, a port, a
name or password in front of the host, or a path that means another place after decoding.
"""

from __future__ import annotations

import base64
import binascii
import re
from urllib.parse import quote, unquote, urljoin, urlsplit

import httpx

MAX_ADDRESS = 2048
MAX_ID = 1024
_HOST = re.compile(r"(?=.{1,253}$)(?:[a-z0-9_-]{1,63}\.)*[a-z0-9_-]{1,63}")
_NOT_IN_ADDRESS = re.compile(r"[\x00-\x20\x7f\\]")
_ESCAPE = re.compile(r"%([0-9A-Fa-f]{2})")
_LONE_PERCENT = re.compile(r"%(?![0-9A-Fa-f]{2})")
_UNRESERVED = frozenset(b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")
_SAFE = "/%:@!$&'()*+,;=~-._"
# Added by advertising and newsletters; the page is the same without them.
_TRACKING = re.compile(r"(utm_[a-z]+|gclid|fbclid|msclkid|mc_cid|mc_eid)(=|$)", re.IGNORECASE)
_HIGH_ESCAPES = re.compile(rb"%([89A-F][0-9A-F])")


def host_name(value: str) -> str | None:
    """The host in the form that goes over the network, or None when it is not a host."""
    try:
        host = httpx.URL(f"https://{value}/").raw_host.decode("ascii")
    except (httpx.InvalidURL, UnicodeError):
        return None
    host = host.removesuffix(".").lower()
    return host if _HOST.fullmatch(host) else None


def escaped(text: str, *, also_safe: str = "") -> str:
    """Percent-encoding in one form (RFC 3986, section 6.2.2), so equal paths are equal text."""

    def one_form(match: re.Match[str]) -> str:
        byte = int(match[1], 16)
        return chr(byte) if byte in _UNRESERVED else f"%{byte:02X}"

    text = _LONE_PERCENT.sub("%25", text)
    return _ESCAPE.sub(one_form, quote(text, safe=_SAFE + also_safe, errors="replace"))


def canonical(link: str, *, base: str, host: str) -> str | None:
    """The https address of ``link`` as found at ``base``, or None when it is not on ``host``."""
    link = link.strip()
    if len(link) > MAX_ADDRESS or _NOT_IN_ADDRESS.search(link):
        return None
    try:
        parts = urlsplit(urljoin(base, link))
        port = parts.port
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or "@" in parts.netloc:
        return None
    # An http address is read by https: nothing is ever asked for in the clear.
    if port not in (None, 443 if parts.scheme == "https" else 80):
        return None
    if not parts.hostname or host_name(parts.hostname) != host:
        return None
    path = escaped(parts.path) or "/"
    if any(part in (".", "..") for part in path.split("/")):
        return None
    pairs = [pair for pair in parts.query.split("&") if pair and not _TRACKING.match(pair)]
    query = escaped("&".join(pairs), also_safe="?")
    address = f"https://{host}{path}" + (f"?{query}" if query else "")
    return address if len(address) <= MAX_ADDRESS else None


def path_of(address: str) -> str:
    """Path and query of a canonical address."""
    return "/" + address.removeprefix("https://").partition("/")[2]


def item_id(address: str) -> str | None:
    """The address in base64: ids are logged, and an address can hold names. Escaped letters of
    other scripts take one byte each. None when it is longer than an id may be."""
    short = address.removeprefix("https://").encode("ascii")
    short = _HIGH_ESCAPES.sub(lambda match: bytes([int(match[1], 16)]), short)
    found = base64.urlsafe_b64encode(short).decode().rstrip("=")
    return found if len(found) <= MAX_ID else None


def address_of(provider_item_id: str) -> str | None:
    """The address an id was made from, or None when it is no such id."""
    padded = provider_item_id + "=" * (-len(provider_item_id) % 4)
    try:
        short = base64.b64decode(padded, altchars=b"-_", validate=True)
    except (binascii.Error, ValueError):
        return None
    return "https://" + "".join(chr(b) if b < 0x80 else f"%{b:02X}" for b in short)


def last_part(address: str) -> str:
    """The readable end of the path, for a page without a title; the host for the first page."""
    path = path_of(address).partition("?")[0].strip("/")
    name = unquote(path.rpartition("/")[2]).replace("-", " ").replace("_", " ").strip()
    return name or address.removeprefix("https://").partition("/")[0]
