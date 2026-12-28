"""Pure functions: the title, main text, and links of an HTML page. Nothing in it is run."""

from __future__ import annotations

import codecs
import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from lxml import etree  # type: ignore[import-untyped]

from app.domains.connectors.providers.web_pages.client import ROBOT

MAX_TEXT = 1_000_000
_MAX_TITLE = 500
_CHARSET = re.compile(
    rb"<meta[^>]{0,200}?charset\s*=\s*[\"']?\s*([A-Za-z0-9_:.\-]+)", re.IGNORECASE
)
# Not made for pages; their decoders take hours for a page of some megabytes.
_NOT_FOR_PAGES = frozenset({"idna", "punycode"})
_HEADER_CHARSET = re.compile(r"charset\s*=\s*[\"']?([A-Za-z0-9_:.\-]+)", re.IGNORECASE)
_SPACE = re.compile(r"[ \t\r\n\f\v\xa0]+")
# A line and a paragraph while the text is put together; ``_CONTROL`` keeps both out of pages.
_LINE, _PARAGRAPH = "\x01", "\x02"
# Looks at a run of spaces once, from its beginning: a page can have a million of them.
_BREAKS = re.compile(r"(?<![ \n])[ \n]*[\x01\x02][\x01\x02 \n]*")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_HIDDEN = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden", re.IGNORECASE)
_NEVER_TEXT = frozenset(
    """
    script style noscript template head svg math iframe object embed canvas audio video map
    nav aside button input select textarea datalist dialog
    """.split()
)
_BLOCKS = frozenset(
    """
    address article blockquote body caption dd details div dl dt fieldset figcaption figure footer
    form h1 h2 h3 h4 h5 h6 header hr legend li main ol p pre section summary table tbody tfoot
    thead tr ul
    """.split()
)
_APART = frozenset(["h1", "h2", "h3", "h4", "h5", "h6", "p", "table", "blockquote", "pre"])


@dataclass(frozen=True)
class HtmlPage:
    title: str
    text: str
    # As written, with the address they are relative to.
    links: tuple[str, ...]
    base: str
    robots: tuple[str, ...]
    asks_password: bool


def parse_page(body: bytes, content_type: str) -> HtmlPage | None:
    """None when there is no HTML in it."""
    text = _CONTROL.sub("", _decoded(body, content_type))
    parser = etree.HTMLParser(
        encoding="utf-8", no_network=True, remove_comments=True, remove_pis=True, huge_tree=False
    )
    root = etree.fromstring(text.encode("utf-8", "replace"), parser)
    if root is None:
        return None
    links, base, robots, password = _facts(root)
    return HtmlPage(_title(root), _main_text(root), links, base, robots, password)


def _decoded(body: bytes, content_type: str) -> str:
    declared = _HEADER_CHARSET.search(content_type)
    in_page = _CHARSET.search(body[:4096])
    names = [declared[1] if declared else "", in_page[1].decode() if in_page else "", "utf-8"]
    if body.startswith((b"\xef\xbb\xbf", b"\xff\xfe", b"\xfe\xff")):
        names.insert(0, "utf-8-sig" if body.startswith(b"\xef") else "utf-16")
    for name in filter(None, names):
        try:
            if codecs.lookup(name).name in _NOT_FOR_PAGES:
                continue
            return body.decode(name)
        except (LookupError, ValueError):
            continue
    return body.decode("cp1252", "replace")


def _facts(root: Any) -> tuple[tuple[str, ...], str, tuple[str, ...], bool]:
    links: dict[str, None] = {}
    robots: list[str] = []
    base = ""
    password = False
    for element in root.iter("a", "base", "meta", "input"):
        if element.tag == "a":
            if "nofollow" not in (element.get("rel") or "").lower().split():
                links[element.get("href") or ""] = None
        elif element.tag == "base":
            base = base or element.get("href") or ""
        elif element.tag == "input":
            password |= (element.get("type") or "").strip().lower() == "password"
        elif (element.get("name") or "").strip().lower() in ("robots", ROBOT.lower()):
            robots.append(element.get("content") or "")
    links.pop("", None)
    return tuple(links), base, tuple(robots), password


def _title(root: Any) -> str:
    for path in ("//head//title", "//h1"):
        for element in root.xpath(path):
            title = _SPACE.sub(" ", "".join(element.itertext())).strip()
            if title:
                return title[:_MAX_TITLE].strip()
    return ""


def _main_text(root: Any) -> str:
    """The part the page names as its main content, or everything but menus and the like."""
    main = root.xpath("//main | //*[@role='main']")
    articles = root.xpath("//article")
    chosen = main[:1] or (articles if len(articles) == 1 else [])
    text = _text(chosen[0], frozenset({"footer"})) if chosen else ""
    return text or _text(root, frozenset({"header", "footer"}))


def _text(top: Any, also_left_out: frozenset[str]) -> str:
    joined = _BREAKS.sub(
        lambda found: "\n\n" if _PARAGRAPH in found[0] else "\n",
        "".join(_pieces(top, also_left_out)),
    )
    lines = [line.strip().removesuffix(" |").strip() for line in joined.split("\n")]
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    return text[:MAX_TEXT].strip()


def _pieces(top: Any, also_left_out: frozenset[str]) -> Iterator[str]:
    walk = etree.iterwalk(top, events=("start", "end"))
    as_written = 0
    for event, element in walk:
        name = str(element.tag)
        if event == "start":
            if _left_out(element, name, also_left_out):
                walk.skip_subtree()
                continue
            as_written += name == "pre"
            if name in _BLOCKS:
                yield _PARAGRAPH if name in _APART else _LINE
            if name == "li":
                yield "- "
            elif name == "br":
                yield _LINE
            inside = element.text
        else:
            if not _left_out(element, name, also_left_out):
                as_written -= name == "pre"
                if name in ("td", "th"):
                    yield " | "
                elif name in _BLOCKS:
                    yield _PARAGRAPH if name in _APART else _LINE
            inside = element.tail if element is not top else None
        if inside:
            yield inside if as_written else _SPACE.sub(" ", inside)


def _left_out(element: Any, name: str, also: frozenset[str]) -> bool:
    return (
        name in _NEVER_TEXT
        or name in also
        or element.get("hidden") is not None
        or (element.get("aria-hidden") or "").strip().lower() == "true"
        or _HIDDEN.search(element.get("style") or "") is not None
    )
