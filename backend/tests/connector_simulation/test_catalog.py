"""The pages about connectors are complete, current, and have no dead links."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.domains.connectors.services.provider_registry import default_provider_registry
from tests.connector_simulation import catalog

_LINK = re.compile(r"\]\(([^)\s]+)\)")
_CHECKED = (
    catalog.README,
    catalog.ROOT / "docs" / "README.md",
    catalog.PAGE,
    *sorted(catalog.PAGES.glob("*.md")),
)


def _anchors(path: Path) -> set[str]:
    headings = re.findall(r"^#+ (.+)$", path.read_text(encoding="utf-8"), re.MULTILINE)
    return {
        re.sub(r"[^\w\- ]", "", re.sub(r"\]\([^)]*\)", "", heading).lower()).replace(" ", "-")
        for heading in headings
    }


@pytest.mark.parametrize("key", [provider.key for provider in default_provider_registry.list()])
def test_every_connector_has_a_page(key: str) -> None:
    page = catalog.PAGES / f"{catalog.package(key)}.md"
    assert page.exists(), f"write docs/connectors/{page.name}"
    assert "## What is synced" in page.read_text(encoding="utf-8")


def test_the_page_is_current() -> None:
    stored = catalog.PAGE.read_text(encoding="utf-8") if catalog.PAGE.exists() else ""
    assert stored == catalog.render(), "run `make connector-catalog`"


def test_the_readme_is_current() -> None:
    readme = catalog.README.read_text(encoding="utf-8")
    assert readme == catalog.with_block(readme), "run `make connector-catalog`"


@pytest.mark.parametrize("path", [catalog.README, catalog.ROOT / "docs" / "README.md"])
def test_no_other_number_of_connectors(path: Path) -> None:
    numbers = re.findall(r"\b(\d+) (?:[\w-]+ )?connectors\b", path.read_text(encoding="utf-8"))
    assert set(numbers) <= {str(len(default_provider_registry.list()))}


def test_a_connector_without_a_group_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(catalog.GROUPS, "Websites", {})
    with pytest.raises(ValueError, match="web_pages"):
        catalog.render()


def test_a_connector_in_two_groups_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(catalog.GROUPS, "Twice", {"web_pages": "Pages"})
    with pytest.raises(ValueError, match="two groups"):
        catalog.render()


def test_a_readme_without_marks_is_an_error() -> None:
    with pytest.raises(ValueError, match="needs the marks"):
        catalog.with_block("# Rudix\n")


@pytest.mark.parametrize(
    ("key", "expected"),
    [
        ("github", "Yes"),
        ("amazon_s3", "No, closed"),
        ("confluence", "No, Rudix decides"),
        ("google_drive", "Yes"),
        ("web_pages", "Public"),
    ],
)
def test_who_may_read(key: str, expected: str) -> None:
    assert catalog.readers(default_provider_registry.require(key)) == expected


@pytest.mark.parametrize("path", _CHECKED, ids=lambda path: path.name)
def test_relative_links_lead_somewhere(path: Path) -> None:
    dead = []
    for link in _LINK.findall(path.read_text(encoding="utf-8")):
        if "://" in link or link.startswith("mailto:"):
            continue
        name, _, anchor = link.partition("#")
        target = (path.parent / name).resolve() if name else path
        if not target.exists() or (anchor and anchor not in _anchors(target)):
            dead.append(link)
    assert not dead
