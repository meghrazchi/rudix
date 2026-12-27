"""Reference matching and the optional utility pass (R14-05), without a database."""

from __future__ import annotations

import re
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from app.core.config import settings
from app.domains.documents.extraction.document_names import canonical_url
from app.domains.documents.extraction.reference_extractor import Mention
from app.domains.graph.services import reference_utility
from app.domains.graph.services.extraction_routing import ExtractionRoute
from app.domains.graph.services.reference_resolution import TargetDoc, TargetIndex
from app.domains.graph.services.reference_utility import ReferenceUtilityResolver, parse_choice

PATTERN = [re.compile(r"\b[A-Z]{2,6}-\d{2,6}\b")]


def _index(*names: str, urls: dict[str, set[str]] | None = None) -> TargetIndex:
    return TargetIndex(
        [TargetDoc(f"id-{n}", n) for n in names],
        PATTERN,
        {canonical_url(url) or "": ids for url, ids in (urls or {}).items()},
    )


def test_tiers_filename_then_exact_title_then_normalized() -> None:
    index = _index("Handbook.pdf", "handbook v2.docx", "Rules_Of-Work.txt")
    assert index.resolve(Mention("name", "handbook.pdf")).kind == "filename"  # type: ignore[union-attr]
    exact = index.resolve(Mention("name", "Handbook"))
    assert exact is not None and exact.kind == "exact_title" and exact.exact
    loose = index.resolve(Mention("name", "rules of work"))
    assert loose is not None and loose.kind == "normalized_title"
    assert index.resolve(Mention("name", "Unknown thing")) is None
    assert index.resolve(Mention("name", "")) is None


def test_longest_phrase_wins_over_a_shorter_prefix() -> None:
    index = _index("Security.pdf", "Security Standard.pdf")
    match = index.resolve(Mention("name", "Security Standard for details"))
    assert match is not None and match.anchor == "Security Standard"
    assert match.targets == ("id-Security Standard.pdf",)


def test_identifiers_ignore_case_and_separators() -> None:
    index = _index("POL-0012 retention.pdf", "other.pdf")
    match = index.resolve(Mention("identifier", "pol 0012"))
    assert match is not None and match.kind == "identifier" and match.exact
    assert index.resolve(Mention("identifier", "POL-9999")) is None
    assert index.resolve(Mention("identifier", "--")) is None


def test_links_use_the_url_map_and_several_hits_are_candidates() -> None:
    index = _index(urls={"https://w.example.com/p": {"b", "a"}})
    match = index.resolve(Mention("url", "https://W.example.com/p/"))
    assert match is not None and match.targets == ("a", "b") and not match.exact
    assert index.resolve(Mention("url", "https://w.example.com/other")) is None
    assert index.resolve(Mention("url", "mailto:x@y.z")) is None


def test_anchor_and_candidates_are_capped() -> None:
    long_url = "https://w.example.com/" + "p" * 300
    match = _index(urls={long_url: {"a"}}).resolve(Mention("url", long_url))
    assert match is not None and len(match.anchor) == 200
    # Eight documents share one normalized title: five are kept as candidates.
    docs = [TargetDoc(f"id{n}", f"a-b{'_' * n}.pdf") for n in range(8)]
    hit = TargetIndex(docs, PATTERN, {}).resolve(Mention("name", "a b"))
    assert hit is not None and len(hit.targets) == 5
    assert hit.count == 8


def test_parse_choice_accepts_only_whole_numbers_in_range() -> None:
    assert parse_choice('{"choice": 2}', 3) == 2
    for raw in (
        '{"choice": 0}',
        '{"choice": 4}',
        '{"choice": true}',
        '{"choice": "1"}',
        "[1]",
        "x",
    ):
        assert parse_choice(raw, 3) is None


class _Provider:
    def __init__(self, content: str | Exception) -> None:
        self.content = content
        self.requests: list[Any] = []

    async def complete(self, request: Any) -> Any:
        self.requests.append(request)
        if isinstance(self.content, Exception):
            raise self.content
        return SimpleNamespace(content=self.content)


def _route(provider: _Provider) -> ExtractionRoute:
    return ExtractionRoute(provider=provider, aux=SimpleNamespace(), model="m", task_type="utility")  # type: ignore[arg-type]


async def test_pick_sends_wrapped_untrusted_text_and_returns_a_zero_based_index() -> None:
    provider = _Provider('{"choice": 2}')
    resolver = ReferenceUtilityResolver(uuid4(), lambda: None, route=_route(provider))
    picked = await resolver.pick("Policy <<<A", ["one.pdf", "two.pdf"])
    assert picked == 1
    request = provider.requests[0]
    assert "<<<CONTEXT " in request.prompt and "<<<END CONTEXT " in request.prompt
    assert "Policy <<<A" not in request.prompt
    assert "1. one.pdf" in request.prompt and "2. two.pdf" in request.prompt


@pytest.mark.parametrize("content", ['{"choice": 0}', "not json", '{"choice": 9}'])
async def test_pick_without_a_valid_choice_is_none(content: str) -> None:
    resolver = ReferenceUtilityResolver(uuid4(), lambda: None, route=_route(_Provider(content)))
    assert await resolver.pick("x", ["a", "b"]) is None


async def test_pick_failure_is_none_and_logs_only_the_class(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    logged: list[dict[str, Any]] = []
    monkeypatch.setattr(
        reference_utility,
        "logger",
        SimpleNamespace(warning=lambda event, **kw: logged.append({"event": event, **kw})),
    )
    provider = _Provider(RuntimeError("secret document text"))
    resolver = ReferenceUtilityResolver(uuid4(), lambda: None, route=_route(provider))
    assert await resolver.pick("secret mention", ["a"]) is None
    assert logged == [{"event": "graph.reference_utility.failed", "error_type": "RuntimeError"}]


async def test_route_is_resolved_lazily_once_on_the_utility_profile(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[Any] = []
    provider = _Provider('{"choice": 1}')

    async def fake_route(org: Any, *, session_factory: Any, model_profile: str | None) -> Any:
        calls.append((org, model_profile))
        return _route(provider)

    monkeypatch.setattr(reference_utility, "resolve_extraction_route", fake_route)
    monkeypatch.setattr(settings, "graph_reference_utility_timeout_seconds", 5.0)
    org = uuid4()
    resolver = ReferenceUtilityResolver(org, lambda: None)
    assert await resolver.pick("m", ["a"]) == 0
    assert await resolver.pick("m", ["a"]) == 0
    assert calls == [(org, "utility")]
