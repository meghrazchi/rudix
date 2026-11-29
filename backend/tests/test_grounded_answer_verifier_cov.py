from __future__ import annotations

import pytest

from app.domains.chat.services import grounded_answer_verifier as gav
from app.domains.chat.services.grounded_answer_verifier import VerifierCitation


def citation(**kw: object) -> VerifierCitation:
    base: dict[str, object] = {
        "document_id": "d",
        "chunk_id": "c",
        "filename": "f.pdf",
        "page_number": 1,
        "text_snippet": "t",
    }
    base.update(kw)
    return VerifierCitation(**base)  # type: ignore[arg-type]


def test_claim_citation_indices_are_cleaned() -> None:
    claim = gav._VerifierClaimOutput(
        claim_text="x",
        support_status="supported",
        citation_indices=[2, {"citation_index": 3}, 2, 0, -1, "abc", {"nope": 1}, None, 5],
    )
    assert [ref.citation_index for ref in claim.citation_indices] == [2, 3, 5]
    not_a_list = gav._VerifierClaimOutput.model_validate(
        {"claim_text": "x", "support_status": "unsupported", "citation_indices": "1"}
    )
    assert not_a_list.citation_indices == []


@pytest.mark.parametrize(
    ("status", "score"),
    [
        ("supported", 1.0),
        ("partially_supported", 0.65),
        ("not_enough_evidence", 0.2),
        ("unverifiable", 0.3),
        ("conflicting", 0.0),
        ("unsupported", 0.0),
    ],
)
def test_evidence_match_score(status: str, score: float) -> None:
    assert gav._evidence_match_score(status) == score


@pytest.mark.parametrize(
    ("status", "score"),
    [
        ("trusted", 1.0),
        ("uploaded", 0.9),
        ("unknown", 0.75),
        (None, 0.75),
        ("stale", 0.55),
        ("revoked", 0.2),
        ("deleted", 0.0),
        ("something-else", 0.75),
    ],
)
def test_source_trust_score(status: str | None, score: float) -> None:
    assert gav._source_trust_score(status) == score


@pytest.mark.parametrize(
    ("quality", "warn", "mult"),
    [
        ("high", True, 0.82),
        ("high", False, 1.0),
        ("not_required", False, 1.0),
        (None, False, 1.0),
        ("medium", False, 0.92),
        ("low", False, 0.75),
        ("failed", False, 0.5),
        ("other", False, 0.9),
    ],
)
def test_ocr_quality_multiplier(quality: str | None, warn: bool, mult: float) -> None:
    assert gav._ocr_quality_multiplier(quality, warn) == mult


def test_citation_support_quality_combines_penalties() -> None:
    assert gav._citation_support_quality(citation(source_trust_status="trusted")) == 1.0
    assert gav._citation_support_quality(
        citation(source_trust_status="trusted", doc_is_excluded_status=True)
    ) == pytest.approx(0.1)
    assert gav._citation_support_quality(
        citation(source_trust_status="trusted", doc_expired_warning=True, doc_stale_warning=True)
    ) == pytest.approx(0.45)
    assert gav._citation_support_quality(
        citation(source_trust_status="trusted", doc_stale_warning=True)
    ) == pytest.approx(0.75)
    assert (
        gav._citation_support_quality(
            citation(source_trust_status="deleted", doc_ocr_quality_status="failed")
        )
        == 0.0
    )
