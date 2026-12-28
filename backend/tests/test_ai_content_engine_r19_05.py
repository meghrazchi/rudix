"""Pattern, keyword, and built-in detectors (1.9.0, R19-05)."""

from __future__ import annotations

import random
import threading
from time import perf_counter
from typing import Any

import pytest
from pydantic import ValidationError

from app.core.config import settings
from app.core.settings.ai_content import AiContentSettings
from app.domains.ai_security.content import safe_regex
from app.domains.ai_security.content.configs import checked_config
from app.domains.ai_security.content.engine import Segment, redact_pii, run_text_detectors
from app.domains.ai_security.content.keywords import find_keywords
from app.domains.ai_security.content.safe_regex import (
    PatternError,
    PatternTimeoutError,
    budget_for,
    check_pattern,
    find_matches,
)
from app.domains.ai_security.errors import AiSecurityError
from app.domains.documents.services.dlp_service import scan_text_for_dlp
from app.models.ai_content import ContentDetectorKind
from tests.ai_content_support import SSN, SSN_TEXT, spec

# Exponential for a backtracking matcher: 2^30 ways to split sixty letters.
CATASTROPHIC = r"(a|aa)+$"
HOSTILE = "a" * 60 + "b"


def _find(pattern: str, text: str, **values: Any) -> list[tuple[int, int]]:
    return find_matches(
        pattern, text, **{"ignore_case": False, "budget_ms": 200, "max_matches": 100, **values}
    )


def test_a_catastrophic_pattern_is_stopped_and_leaves_other_threads_running() -> None:
    ticks = 0
    stop = threading.Event()

    def tick() -> None:
        nonlocal ticks
        while not stop.wait(0.005):
            ticks += 1

    thread = threading.Thread(target=tick)
    thread.start()
    started = perf_counter()
    with pytest.raises(PatternTimeoutError):
        _find(CATASTROPHIC, HOSTILE, budget_ms=300)
    elapsed = perf_counter() - started
    stop.set()
    thread.join()
    # Generous upper bound for a loaded machine; without the timeout this takes hours.
    assert 0.25 <= elapsed < 10
    # The matcher released the GIL while it was busy.
    assert ticks >= 3


def test_the_budget_covers_the_whole_text_not_one_match(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = iter([0.0, 0.05, 0.3])
    monkeypatch.setattr(safe_regex, "monotonic", lambda: next(clock))
    with pytest.raises(PatternTimeoutError):
        _find("a", "a a a a")
    assert budget_for("x") == settings.ai_security_regex_timeout_ms
    assert budget_for("x" * 250_000) == 3 * settings.ai_security_regex_timeout_ms
    assert budget_for("x" * 10_000_000) == 20 * settings.ai_security_regex_timeout_ms


@pytest.mark.parametrize(
    "pattern",
    [
        "(",
        "a" * 501,
        "a*",
        "((a{100}){100}){100}",
        "a{1,99999}",
        "(?R)a",
        "(a)(?1)",
        "(?:secret){e<=2}",
        r"\L<words>",
    ],
)
def test_refused_patterns(pattern: str) -> None:
    with pytest.raises(PatternError) as error:
        check_pattern(pattern)
    assert pattern not in str(error.value)


def test_accepted_patterns_and_bounded_matches() -> None:
    check_pattern(r"\p{Lu}{2}-\d{4,6}")
    assert _find(r"\d{2}", "11 22 33", max_matches=2) == [(0, 2), (3, 5)]
    assert _find("abc", "ABC", ignore_case=True) == [(0, 3)]
    # A pattern can match nothing at a position without being refused by the empty text check.
    assert _find(r"(?=b)|bc", "abc") == []


@pytest.mark.parametrize(
    ("positive", "negative", "code"),
    [
        (["CASE-12"], ["other"], "pattern_test_failed"),
        (["CASE-1234"], ["CASE-9999"], "pattern_test_failed"),
        (["CASE-1234"], [], "invalid_config"),
    ],
)
def test_a_pattern_has_to_pass_its_own_examples(
    positive: list[str], negative: list[str], code: str
) -> None:
    raw = {
        "pattern": r"CASE-\d{4}",
        "positive_examples": positive,
        "negative_examples": negative,
    }
    with pytest.raises(AiSecurityError) as error:
        checked_config(ContentDetectorKind.regex, raw)
    assert error.value.code == code
    assert "CASE" not in error.value.message


def test_a_slow_or_invalid_pattern_is_refused_on_save(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "ai_security_regex_timeout_ms", 50)
    raw: dict[str, object] = {"positive_examples": ["aa"], "negative_examples": [HOSTILE]}
    with pytest.raises(AiSecurityError) as slow:
        checked_config(ContentDetectorKind.regex, {**raw, "pattern": CATASTROPHIC})
    with pytest.raises(AiSecurityError) as broken:
        checked_config(ContentDetectorKind.regex, {**raw, "pattern": "("})
    assert (slow.value.code, broken.value.code) == ("pattern_too_slow", "invalid_pattern")


def test_other_configs_are_validated_without_repeating_values() -> None:
    assert checked_config(ContentDetectorKind.builtin_pii, {}) == {}
    stored = checked_config(ContentDetectorKind.keywords, {"terms": ["Falcon", "Falcon"]})
    assert stored == {"terms": ["Falcon"], "min_count": 1, "within_words": None}
    for kind, raw in (
        (ContentDetectorKind.keywords, {"terms": ["--- !!"]}),
        (ContentDetectorKind.topic, {"description": SSN_TEXT, "examples": [SSN_TEXT]}),
        (ContentDetectorKind.builtin_pii, {"value": SSN}),
    ):
        with pytest.raises(AiSecurityError) as error:
            checked_config(kind, raw)
        assert error.value.code == "invalid_config" and SSN not in error.value.message


def test_keywords_match_whole_words_phrases_and_proximity() -> None:
    text = "Project Falcon: the falconry club. PROJECT  falcon, budget; far far away budget."
    assert [text[a:b] for a, b in find_keywords(("project falcon", "project"), text)] == [
        "Project Falcon",
        "PROJECT  falcon",
    ]
    assert find_keywords(("project eagle",), text) == []
    near = find_keywords(("project falcon", "budget"), text, within_words=3)
    assert [text[a:b] for a, b in near] == ["PROJECT  falcon", "budget"]


def test_builtin_counts_are_exactly_the_dlp_counts() -> None:
    """The same patterns over the same joined text, on fixed and on generated documents."""
    pieces = [
        SSN,
        "4111 1111 1111 1111",
        "jane@corp.io",
        "someone@example.com",
        "+1 (415) 555-0100",
        "DE89ABCD1234567X",
        "000-12-3456",
        "plain words",
        "415",
        "555-0100",
        "\n",
    ]
    rng = random.Random(19)
    documents = [[SSN_TEXT, "555-1234"], ["", ""], ["call 415", "555-0100 now"]] + [
        [" ".join(rng.choices(pieces, k=12)) for _ in range(rng.randint(1, 4))] for _ in range(200)
    ]
    for pages in documents:
        expected = scan_text_for_dlp("\n".join(pages), min_findings=1)
        [found] = run_text_detectors(
            [spec()], [Segment(text, page=i) for i, text in enumerate(pages)]
        )
        assert found.count == expected.total_findings
        assert dict(found.categories) == {f.category: f.count for f in expected.findings}
        assert sum(place.count for place in found.locations) == found.count


def test_detections_locate_and_bound(monkeypatch: pytest.MonkeyPatch) -> None:
    segments = [
        Segment("CASE-1234 CASE-1235", page=1, chunk_index=0),
        Segment("nothing", page=2, chunk_index=1),
        Segment("CASE-7777 project falcon", page=3, chunk_index=2),
    ]
    few = {"terms": ["falcon"], "min_count": 2, "within_words": None}
    specs = [spec("regex"), spec("keywords"), spec("keywords", config=few), spec("topic")]
    regex_, keywords, too_few = run_text_detectors(specs, segments)
    assert [(p.page, p.chunk_index, p.count) for p in regex_.locations] == [(1, 0, 2), (3, 2, 1)]
    assert (keywords.count, keywords.categories) == (1, (("keywords", 1),))
    assert (too_few.count, too_few.locations, too_few.categories) == (0, (), ())
    monkeypatch.setattr(settings, "ai_security_finding_max_locations", 1)
    monkeypatch.setattr(settings, "ai_security_scan_max_chars", 20)
    [bounded] = run_text_detectors([spec("regex")], segments)
    assert (bounded.count, bounded.error, len(bounded.locations)) == (2, "text_too_long", 1)
    monkeypatch.setattr(settings, "ai_security_scan_max_chars", 1000)
    monkeypatch.setattr(settings, "ai_security_regex_timeout_ms", 20)
    slow = spec("regex", config={"pattern": CATASTROPHIC})
    [stopped, after] = run_text_detectors([slow, spec("regex")], [Segment(HOSTILE)])
    assert (stopped.error, stopped.count, after.error) == ("timeout", 0, None)


def test_redaction_removes_only_the_matches() -> None:
    cleaned, count = redact_pii(f"See [1]. {SSN}! Mail jane@corp.io, not a@example.com [2]")
    assert cleaned == "See [1]. [REDACTED]! Mail [REDACTED], not a@example.com [2]"
    assert count == 2
    # Overlapping matches (an address that ends in a number) are removed once.
    assert redact_pii("x 123-45-6789@corp.io y")[0] == "x [REDACTED] y"
    assert redact_pii("nothing here [1]") == ("nothing here [1]", 0)


def test_topic_bands_must_be_in_order() -> None:
    with pytest.raises(ValidationError):
        AiContentSettings(
            ai_security_topic_high_similarity=0.3, ai_security_topic_medium_similarity=0.5
        )
