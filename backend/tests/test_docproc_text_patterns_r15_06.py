"""docproc text (R15-06): the generated Rust DLP patterns and parity fixture stay equal to
the Python definitions, and the DLP policy applies to precomputed finding counts."""

from __future__ import annotations

import re
from types import SimpleNamespace
from typing import Any

import pytest

from app.domains.documents.services.dlp_service import (
    DlpFinding,
    dlp_result_from_findings,
    scan_text_for_dlp,
)
from scripts.docproc_corpus import dlp_patterns, text_parity

# --- generated patterns and parity fixture -------------------------------------------------


def test_the_rust_dlp_patterns_are_generated_from_the_python_definitions() -> None:
    assert dlp_patterns.is_current(), "run: backend/scripts/docproc_text_parity.py patterns"
    generated = dlp_patterns.generate()
    assert [p["category"] for p in generated["patterns"]] == [
        "ssn",
        "credit_card",
        "email_address",
        "phone_number",
        "iban",
    ]
    ssn = generated["patterns"][0]
    assert ssn["ascii"] is True and "(?!" not in ssn["regex"]
    assert [g["group"] for g in ssn["guards"]] == [1, 2, 3]


def test_the_rust_parity_fixture_is_what_python_produces_now() -> None:
    assert text_parity.FIXTURE_PATH.read_text(encoding="utf-8") == text_parity.render(), (
        "run: backend/scripts/docproc_text_parity.py fixtures"
    )


@pytest.mark.parametrize(
    ("pattern", "flags", "message"),
    [
        (r"a(?=b)", re.UNICODE, "look-around"),
        (r"(?<=a)b", re.UNICODE, "look-around"),
        (r"a+(?!b)c", re.UNICODE, "variable-width"),
        (r"(a|b)(?!b)c", re.UNICODE, "variable-width"),
        (r"(a)\1", re.UNICODE, "backreference"),
        (r"[\S]", re.UNICODE, "inside a character class"),
        (r"[a[b]", re.UNICODE, "nested"),
        (r"[ab", re.UNICODE, "unterminated"),
        (r"(a", re.UNICODE, "unbalanced"),
        (r"a{x}(?!b)c", re.UNICODE, "malformed quantifier"),
        (r"(?!a(?:b))c", re.UNICODE, "inside a lookahead"),
        (r"(?!a)|b", re.UNICODE, "without an atom"),
        (r"(?!a)", re.UNICODE, "without an atom"),
        ("(?!a)\\", re.UNICODE, "dangling"),
        (r"abc", re.UNICODE | re.IGNORECASE, "flags"),
    ],
)
def test_the_pattern_converter_refuses_what_it_cannot_translate(
    pattern: str, flags: int, message: str
) -> None:
    compiled: Any = SimpleNamespace(pattern=pattern, flags=flags)
    with pytest.raises(dlp_patterns.UnsupportedPattern, match=message):
        dlp_patterns.convert_pattern("x", compiled)


def test_the_pattern_converter_translates_space_groups_and_lookaheads() -> None:
    unicode = dlp_patterns.convert_pattern("x", re.compile(r"\b(a)\s[\s,]\S(?!0{2})\d{2}(c|d)"))
    assert unicode == {
        "category": "x",
        "ascii": False,
        "regex": r"\b(?:a)[\s\x1c-\x1f][\s\x1c-\x1f,][^\s\x1c-\x1f](\d{2})(?:c|d)",
        "guards": [{"group": 1, "regex": "^(?:0{2})"}],
    }
    ascii_mode = dlp_patterns.convert_pattern("y", re.compile(r"^(?:ab)x{2}(?!1)\d", re.ASCII))
    assert ascii_mode["regex"] == r"(?-u)^(?:ab)x{2}(\d)"
    assert ascii_mode["guards"] == [{"group": 1, "regex": "(?-u)^(?:1)"}]


# --- DLP policy on precomputed counts ------------------------------------------------------


def test_dlp_policy_applies_to_precomputed_counts() -> None:
    findings = [DlpFinding("ssn", 2), DlpFinding("iban", 1)]
    blocked = dlp_result_from_findings(findings, action="reject", min_findings=3)
    assert (blocked.action, blocked.total_findings) == ("reject", 3)
    below = dlp_result_from_findings(findings, action="reject", min_findings=4)
    assert below.action == "allow" and below.findings == findings
    skipped = dlp_result_from_findings([], action="reject", min_findings=0, skipped=True)
    assert skipped.skipped and skipped.action == "allow"
    # The Python scan decides exactly as its counts do.
    text = "SSN 123-45-6789, 123-45-6780 and 123-45-6781"
    scanned = scan_text_for_dlp(text, action="quarantine", min_findings=3)
    again = dlp_result_from_findings(scanned.findings, action="quarantine", min_findings=3)
    assert again.to_dict() == scanned.to_dict() and again.action == "quarantine"
