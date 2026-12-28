"""Keywords in every script, however they are written (1.9.0, R19-05)."""

from __future__ import annotations

import logging
from time import perf_counter
from types import SimpleNamespace
from typing import Any
from unicodedata import normalize
from uuid import uuid4

import pytest

from app.core.config import settings
from app.core.metrics import registry
from app.domains.ai_security.content import configs
from app.domains.ai_security.content.configs import checked_config
from app.domains.ai_security.content.engine import Segment, run_text_detectors
from app.domains.ai_security.content.keywords import find_keywords, tokenize
from app.domains.ai_security.errors import AiSecurityError
from app.domains.portability.services.apply.transform import Transformed, _usable_detector
from app.models.ai_content import ContentDetectorKind
from tests.ai_content_support import SSN, spec

ZWNJ, ZWSP, SOFT_HYPHEN = "\u200c", "\u200b", "\u00ad"


def _hits(terms: str | tuple[str, ...], text: str, **values: Any) -> list[str]:
    wanted = (terms,) if isinstance(terms, str) else terms
    return [text[start:end] for start, end in find_keywords(wanted, text, **values)]


@pytest.mark.parametrize(
    ("term", "text", "expected"),
    [
        ("falcon", "ＦＡＬＣＯＮ now", ["ＦＡＬＣＯＮ"]),
        (
            "falcon",
            f"fal{ZWSP}con, FAL{SOFT_HYPHEN}CON!",
            [f"fal{ZWSP}con", f"FAL{SOFT_HYPHEN}CON"],
        ),
        ("résumé", f"The {normalize('NFD', 'Résumé')}.", [normalize("NFD", "Résumé")]),
        ("office", "Oﬃce", ["Oﬃce"]),
        ("resume", "résumé", []),
        ("falcon", "falconry", []),
        ("straße", "STRASSE", ["STRASSE"]),
        # Persian and Arabic: one word, typed with either keyboard, vowel marks, or a stretch.
        ("تعدیل نیرو", "طرح تعديل نيرو محرمانه است", ["تعديل نيرو"]),
        ("كتاب", "کتاب", ["کتاب"]),
        ("می‌خواهم", "ميخواهم", ["ميخواهم"]),
        ("سرية", "سرّية", ["سرّية"]),
        ("سری", "ســری", ["ســری"]),
        ("طرح ۱۲", "طرح 12", ["طرح 12"]),
        ("إعادة", "اعاده", ["اعاده"]),
        # No spaces between words, or particles attached to them.
        ("裁员计划", "公司的裁员计划将于周一公布。", ["裁员计划"]),
        ("リストラ", "来月ﾘｽﾄﾗを行う", ["ﾘｽﾄﾗ"]),
        ("データ", "全ﾃﾞｰﾀです", ["ﾃﾞｰﾀ"]),
        ("ปลดพนักงาน", "บริษัทจะปลดพนักงานในเดือนหน้า", ["ปลดพนักงาน"]),
        ("구조조정", "회사는 구조조정을 한다", ["구조조정"]),
        ("裁员计划", "公司的裁员\n计划", ["裁员\n计划"]),
        ("Falcon計画", "極秘FALCON計画の件", ["FALCON計画"]),
        ("Falcon 計画", "極秘 falcon\n計画", ["falcon\n計画"]),
        ("falcon", "極秘falcon計画", ["falcon"]),
        ("裁员", "no such word", []),
        ("々々", "裁员", []),
    ],
)
def test_a_term_is_found_however_it_is_written(term: str, text: str, expected: list[str]) -> None:
    assert _hits(term, text) == expected


def test_places_in_changed_and_unchanged_runs() -> None:
    korean = normalize("NFD", "구조조정")
    assert _hits("구조조정", f"회사 {korean}을") == [korean]
    # The last character of a run ends where the run ends, marks included.
    assert _hits("データ", "ﾃﾞｰﾀ") == ["ﾃﾞｰﾀ"]
    assert tokenize(f"{ZWNJ}a{ZWNJ} ـ b") == ["a", "b"]


def test_the_longest_term_wins_and_terms_can_be_near_each_other() -> None:
    terms = ("裁员", "裁员计划", "falcon")
    text = "裁员计划和裁员, falcon"
    assert _hits(terms, text) == ["裁员计划", "裁员", "falcon"]
    assert _hits(terms, text, within_words=3) == ["裁员", "falcon"]
    assert _hits(terms, "裁员 " + "x " * 9 + "falcon", within_words=3) == []


def test_long_texts_stay_linear() -> None:
    started = perf_counter()
    assert len(find_keywords(("裁员计划",), "公司的裁员计划" * 40_000)) == 40_000
    assert len(find_keywords(("データ",), "ﾃﾞｰﾀ" * 40_000)) == 40_000
    assert find_keywords(("layoff",), "word " * 200_000) == []
    # Quadratic work on these lengths takes minutes; the bound is generous on purpose.
    assert perf_counter() - started < 30


def test_one_broken_detector_does_not_stop_the_others(monkeypatch: pytest.MonkeyPatch) -> None:
    """Finding 14: for example a pattern that was stored without the API's checks."""
    monkeypatch.setattr(settings, "metrics_enabled", True)
    name = "rudix_ai_security_content_detector_failures_total"
    before = registry.get_sample_value(name) or 0.0
    specs = [
        spec("regex", config={"pattern": "(unclosed secret"}),
        spec("keywords", config={}),
        spec("keywords"),
        spec(),
    ]
    found = run_text_detectors(specs, [Segment(f"project falcon, {SSN}")])
    assert [item.error for item in found] == ["failed", "failed", None, None]
    assert [item.count for item in found] == [0, 0, 1, 1]
    assert registry.get_sample_value(name) == before + 2


def test_an_unusable_detector_is_imported_switched_off(caplog: pytest.LogCaptureFixture) -> None:
    ctx: Any = SimpleNamespace(new_org=uuid4())
    good = {"kind": "keywords", "config": {"terms": ["falcon", "falcon"]}}
    bad = [
        {"kind": "regex", "config": {"pattern": "(unclosed secret"}},
        {"kind": "regex", "config": None},
        {"kind": "unknown", "config": {}},
        {},
    ]
    with caplog.at_level(logging.WARNING):
        for row in [good, *bad]:
            row.update(enabled=True, blocks_answers=True)
            _usable_detector(row, ctx, Transformed())
    assert good["enabled"] and good["config"]["terms"] == ["falcon"]  # type: ignore[index]
    assert all(not row["enabled"] and not row["blocks_answers"] for row in bad)
    assert "unclosed secret" not in caplog.text


def test_all_samples_of_a_pattern_share_one_time_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "ai_security_regex_timeout_ms", 100)
    monkeypatch.setattr(settings, "ai_security_regex_check_timeout_ms", 250)
    clock, budgets = iter(range(100)), []

    def find(*_: Any, budget_ms: int, **__: Any) -> list[tuple[int, int]]:
        budgets.append(budget_ms)
        return [(0, 1)]

    monkeypatch.setattr(configs, "monotonic", lambda: next(clock) * 0.1)
    monkeypatch.setattr(configs, "find_matches", find)
    raw: dict[str, object] = {
        "pattern": "a",
        "positive_examples": ["a"] * 4,
        "negative_examples": ["b"],
    }
    with pytest.raises(AiSecurityError):
        checked_config(ContentDetectorKind.regex, raw)
    assert budgets[0] == 100 and budgets[1] in (49, 50) and budgets[3] < 0


def test_characters_without_a_letter_are_no_words() -> None:
    """A lone Arabic tatweel is a letter for the pattern, and nothing once normalized."""
    assert find_keywords(("--", "falcon"), "\u0640 falcon") == [(2, 8)]
