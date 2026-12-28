from __future__ import annotations

from datetime import date, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.domains.chat.services.source_freshness_service import (
    PREFERRED_SOURCE_BUMP,
    DocumentTrustData,
    SourceFreshnessService,
)

svc = SourceFreshnessService()
TODAY = date(2026, 6, 1)
PAST = TODAY - timedelta(days=3)
FUTURE = TODAY + timedelta(days=3)


def data(**kw: object) -> DocumentTrustData:
    base: dict[str, object] = {"document_id": uuid4(), "trust_status": "current"}
    base.update(kw)
    return DocumentTrustData(**base)  # type: ignore[arg-type]


def test_build_trust_map_skips_documents_without_ids() -> None:
    good_id = uuid4()
    doc = SimpleNamespace(
        id=good_id,
        trust_status=None,
        review_status="",
        review_owner_id=None,
        review_due_date=None,
        expiry_date=None,
        version_label="v2",
        review_date=None,
        effective_date=None,
        stale_after_days=30,
        superseded_by_document_id=None,
        trust_level="high",
    )
    no_id = SimpleNamespace(id=None)
    result = svc.build_trust_map([no_id, doc])  # type: ignore[list-item]
    assert list(result) == [str(good_id)]
    built = result[str(good_id)]
    assert built.trust_status == "current" and built.review_status is None
    assert built.quality_state is None and built.last_updated_at is None
    assert built.version_label == "v2" and built.stale_after_days == 30

    class StrNone:
        def __str__(self) -> str:
            return "None"

    weird = SimpleNamespace(**{**vars(doc), "id": StrNone()})
    assert svc.build_trust_map([weird]) == {}  # type: ignore[list-item]

    class StrEmpty:
        def __str__(self) -> str:
            return ""

    assert svc.build_trust_map([SimpleNamespace(**{**vars(doc), "id": StrEmpty()})]) == {}  # type: ignore[list-item]


@pytest.mark.parametrize(
    ("kwargs", "state"),
    [
        ({"trust_status": "archived"}, "deprecated"),
        ({"trust_status": "superseded"}, "deprecated"),
        ({"trust_status": "expired"}, "expired"),
        ({"trust_status": "stale"}, "stale"),
        ({"trust_status": "needs_review"}, "unreviewed"),
        ({"trust_status": "unreviewed"}, "unreviewed"),
        ({"trust_status": "draft"}, "draft"),
        ({"trust_status": "verified"}, "current"),
        ({"trust_status": "current", "review_due_date": PAST}, "unreviewed"),
        ({"trust_status": "current", "expiry_date": PAST}, "expired"),
        ({"trust_status": "reviewed", "review_date": PAST}, "stale"),
        ({"trust_status": "mystery"}, "unknown"),
    ],
)
def test_derive_freshness_state(kwargs: dict[str, object], state: str) -> None:
    assert svc.derive_freshness_state(data(**kwargs), today=TODAY) == state


def test_derive_freshness_state_none_and_raw_status_fallbacks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert svc.derive_freshness_state(None) == "unknown"
    # Effective status unknown, but the raw status still maps (defensive fallbacks).
    monkeypatch.setattr(svc, "compute_effective_trust_status", lambda *a, **k: "other")
    assert svc.derive_freshness_state(data(trust_status="DRAFT")) == "draft"
    assert svc.derive_freshness_state(data(trust_status="Trusted")) == "current"
    assert svc.derive_freshness_state(data(trust_status="weird")) == "unknown"
    assert svc.derive_freshness_state(data(trust_status="")) == "current"


@pytest.mark.parametrize(
    ("kwargs", "state"),
    [
        ({"quality_state": " Verified "}, "verified"),
        ({"trust_status": "draft"}, "draft"),
        ({"trust_status": "verified"}, "verified"),
        ({"trust_status": "reviewed"}, "reviewed"),
        ({"trust_status": "current"}, "reviewed"),
        ({"trust_status": "trusted"}, "reviewed"),
        ({"trust_status": "needs_review"}, "unreviewed"),
        ({"trust_status": "stale"}, "stale"),
        ({"trust_status": "expired"}, "expired"),
        ({"trust_status": "archived"}, "archived"),
        ({"trust_status": "deprecated"}, "deprecated"),
        ({"trust_status": "superseded"}, "deprecated"),
        ({"trust_status": "unreviewed"}, "unreviewed"),
        ({"trust_status": "something"}, "unreviewed"),
    ],
)
def test_derive_quality_state(kwargs: dict[str, object], state: str) -> None:
    assert svc.derive_quality_state(data(**kwargs), today=TODAY) == state


def test_derive_quality_state_none() -> None:
    assert svc.derive_quality_state(None) is None


@pytest.mark.parametrize(
    ("kwargs", "status"),
    [
        ({"trust_status": "verified"}, "verified"),
        ({"trust_status": "verified", "review_date": PAST}, "stale"),
        ({"trust_status": "verified", "review_date": FUTURE}, "verified"),
        ({"quality_state": "reviewed", "trust_status": "stale"}, "reviewed"),
        ({"trust_status": "expired"}, "expired"),
        ({"trust_status": "draft"}, "draft"),
        # "unreviewed" defers to the legacy review/trust status when it is conclusive.
        ({"quality_state": "unreviewed", "review_status": "verified"}, "verified"),
        ({"quality_state": "unreviewed", "trust_status": "current"}, "current"),
        ({"quality_state": "unreviewed", "trust_status": "expired"}, "expired"),
        ({"quality_state": "unreviewed", "trust_status": "weird"}, "unreviewed"),
        ({"trust_status": "current", "expiry_date": PAST}, "expired"),
        ({"trust_status": "current", "review_due_date": PAST}, "needs_review"),
        ({"trust_status": "current", "review_date": PAST}, "stale"),
        ({"trust_status": "current", "review_date": FUTURE}, "current"),
        ({"trust_status": "needs_review"}, "needs_review"),
    ],
)
def test_compute_effective_trust_status(kwargs: dict[str, object], status: str) -> None:
    assert svc.compute_effective_trust_status(data(**kwargs), today=TODAY) == status


def test_compute_effective_trust_status_defaults_today() -> None:
    old = date.today() - timedelta(days=2)
    assert svc.compute_effective_trust_status(data(review_date=old)) == "stale"
    assert (
        svc.compute_effective_trust_status(data(trust_status="verified", review_date=old))
        == "stale"
    )


def test_filter_excluded_flags() -> None:
    ids = {
        "arch": data(trust_status="archived"),
        "exp": data(trust_status="expired"),
        "stale": data(trust_status="stale"),
        "review": data(review_due_date=PAST),
        "ok": data(),
    }
    docs = [*ids, "missing"]
    default = svc.filter_excluded(docs, ids, today=TODAY)
    assert default.excluded_document_ids == {"arch", "exp"}
    assert default.excluded_count == 2
    assert default.stale_document_ids == {"stale", "review"}
    keep_expired = svc.filter_excluded(docs, ids, exclude_expired=False, today=TODAY)
    assert keep_expired.excluded_document_ids == {"arch"}
    assert keep_expired.stale_document_ids == {"exp", "stale", "review"}
    no_exclusion = svc.filter_excluded(docs, ids, exclude_deprecated=False, today=TODAY)
    assert no_exclusion.excluded_document_ids == frozenset()
    assert no_exclusion.stale_document_ids == {"exp", "stale", "review"}


def test_trust_score_multiplier() -> None:
    tm = {"v": data(trust_status="verified"), "s": data(trust_status="stale"), "m": data()}
    assert svc.apply_trust_score_multiplier(0.5, "missing", tm) == 0.5
    assert svc.apply_trust_score_multiplier(0.5, "v", tm, today=TODAY) == pytest.approx(
        0.5 * 1.15 + PREFERRED_SOURCE_BUMP
    )
    assert svc.apply_trust_score_multiplier(0.99, "v", tm, today=TODAY) == 1.0
    assert svc.apply_trust_score_multiplier(0.5, "s", tm, today=TODAY) == pytest.approx(0.35)
    assert svc.apply_trust_score_multiplier(0.5, "m", tm, today=TODAY) == 0.5


def test_exclusion_fallback() -> None:
    kept, used = svc.apply_exclusion_fallback([1], [1, 2], frozenset({"a"}))
    assert (kept, used) == ([1], False)
    assert svc.apply_exclusion_fallback([], [1, 2], frozenset()) == ([], False)
    assert svc.apply_exclusion_fallback([], [], frozenset({"a"})) == ([], False)
    assert svc.apply_exclusion_fallback([], [1, 2], frozenset({"a"})) == ([1, 2], True)


def _reasons(**counts) -> list[str]:
    return [text for _, text in svc.build_warnings(**counts)]


def test_build_warning_reasons() -> None:
    none = _reasons(
        stale_count=0,
        excluded_count=0,
        unreviewed_count=0,
        deprecated_count=0,
        draft_count=0,
        all_excluded_fallback=False,
    )
    assert none == []
    many = _reasons(
        stale_count=2,
        excluded_count=1,
        unreviewed_count=2,
        deprecated_count=2,
        draft_count=2,
        all_excluded_fallback=True,
    )
    assert many[0].startswith("All preferred sources were excluded")
    text = " ".join(many)
    assert "2 cited sources" in text
    assert "2 sources pending review" in text
    assert "2 draft sources were cited" in text
    not_fallback = " ".join(
        _reasons(
            stale_count=0,
            excluded_count=3,
            unreviewed_count=0,
            deprecated_count=2,
            draft_count=0,
            all_excluded_fallback=False,
        )
    )
    assert "2 deprecated or archived sources were used" in not_fallback
    assert "3 sources excluded from retrieval" in not_fallback
    assert "1 deprecated or archived source was used" in " ".join(
        _reasons(
            stale_count=0,
            excluded_count=1,
            unreviewed_count=0,
            deprecated_count=1,
            draft_count=0,
            all_excluded_fallback=False,
        )
    )
    single = _reasons(
        stale_count=1,
        excluded_count=0,
        unreviewed_count=1,
        deprecated_count=1,
        draft_count=1,
        all_excluded_fallback=False,
    )
    joined = " ".join(single)
    assert "1 cited source may be outdated" in joined
    assert "1 source pending review" in joined
    assert "1 draft source were cited" in joined


@pytest.mark.parametrize("marked", ["deprecated", "superseded", "archived", "expired"])
@pytest.mark.parametrize("quality", [None, "verified", "unreviewed"])
def test_a_withdrawn_file_stays_withdrawn_next_to_default_columns(
    marked: str, quality: str | None
) -> None:
    """A trust update alone leaves review_status "current", the column default."""
    trust = data(trust_status=marked, review_status="current", quality_state=quality)
    assert svc.compute_effective_trust_status(trust, today=TODAY) == marked
    result = svc.filter_excluded(["d"], {"d": trust}, today=TODAY)
    assert result.excluded_document_ids == {"d"}


def test_a_more_exact_review_state_wins_over_the_mark() -> None:
    trust = data(trust_status="deprecated", review_status="archived")
    assert svc.compute_effective_trust_status(trust, today=TODAY) == "archived"


@pytest.mark.parametrize("review", ["stale", "archived"])
def test_an_unreviewed_file_keeps_its_review_status(review: str) -> None:
    trust = data(quality_state="unreviewed", review_status=review)
    assert svc.compute_effective_trust_status(trust, today=TODAY) == review
