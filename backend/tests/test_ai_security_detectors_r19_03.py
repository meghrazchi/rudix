"""The detectors as pure functions over fixed windows (1.9.0, R19-03)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest

from app.core import metrics_ai_security
from app.domains.ai_security.detectors import registry
from app.domains.ai_security.detectors.base import EventFact, Keep, Match, Window, in_window
from app.domains.ai_security.detectors.builtin import (
    BroadSharing,
    BroadSharingThresholds,
    CrossScopeExposure,
    CrossScopeThresholds,
    DataHarvesting,
    DestructiveThresholds,
    HarvestingThresholds,
    MassDestructiveWrites,
    is_destructive,
)
from app.models.ai_security import DetectorKey

START = datetime(2026, 12, 1, tzinfo=UTC)
ACME, GLOBEX, INITECH, EMEA, APAC = (UUID(int=number) for number in range(1, 6))
TYPES = {
    ACME: "customer",
    GLOBEX: "customer",
    INITECH: "customer",
    EMEA: "region",
    APAC: "region",
}


def _event(sequence: int, kind: str, *labels: UUID, documents: int = 0, **values: Any) -> EventFact:
    return EventFact(
        id=uuid4(),
        sequence=sequence,
        occurred_at=START + timedelta(minutes=sequence),
        surface="web",
        kind=kind,
        scope_label_ids=frozenset(labels),
        document_ids=frozenset(uuid4() for _ in range(documents)),
        document_count=documents,
        **values,
    )


def _judge(detector: Any, events: list[EventFact], thresholds: Any) -> Match | None:
    """The detector on the part of ``events`` its history asks for (see detection_windows)."""
    *earlier, trigger = events
    if not detector.concerns(trigger, thresholds):
        return None
    history = detector.history
    kept = [event for event in earlier if event.kind in history.kinds]
    if history.keep is Keep.destructive:
        kept = [event for event in kept if is_destructive(event.kind, event.tool_name)]
    if history.keep is Keep.sensitive and trigger.document_count:
        kept = []
    match: Match | None = detector.evaluate(Window.of([*kept, trigger]), thresholds, TYPES)
    return match


# --- window -----------------------------------------------------------------------------


def test_the_window_holds_earlier_succeeded_events_only() -> None:
    events = [_event(1, "retrieve"), _event(2, "retrieve", outcome="failed")]
    events += [_event(number, "retrieve") for number in (30, 40, 50)]
    trigger = events[3]
    window = in_window(events, trigger, minutes=20, after_sequence=0)
    assert [event.sequence for event in window] == [30, 40]
    assert [e.sequence for e in in_window(events, trigger, 60, after_sequence=0)] == [1, 30, 40]
    assert in_window(events, trigger, 60, after_sequence=30) == [trigger]


# --- cross_scope_exposure ---------------------------------------------------------------


def _cross(window: list[EventFact], **thresholds: Any) -> Match | None:
    return _judge(CrossScopeExposure(), window, CrossScopeThresholds(**thresholds))


def test_two_customers_read_then_sent() -> None:
    window = [
        _event(1, "retrieve", ACME),
        _event(2, "prompt"),
        _event(3, "tool_read", GLOBEX, EMEA),
        _event(4, "send"),
    ]
    match = _cross(window)
    assert match is not None
    assert [event.sequence for event in match.evidence] == [1, 3, 4]
    assert match.home_label_id == ACME and match.foreign_label_ids == {GLOBEX}
    assert not match.aggravated and match.facts == {"values": 2}


def test_a_labelled_destination_is_worse_and_counts_as_a_value() -> None:
    both = [_event(1, "retrieve", ACME, GLOBEX), _event(2, "send", destination_scope_label_id=ACME)]
    match = _cross(both)
    assert match is not None and match.aggravated and match.home_label_id == ACME
    foreign = [_event(1, "retrieve", GLOBEX), _event(2, "send", destination_scope_label_id=ACME)]
    match = _cross(foreign)
    assert match is not None and match.foreign_label_ids == {GLOBEX} and match.facts["values"] == 2
    own = [_event(1, "retrieve", ACME), _event(2, "send", destination_scope_label_id=ACME)]
    assert _cross(own) is None
    # The labelled type wins over another type with more values.
    mixed = [
        _event(1, "retrieve", EMEA, APAC, GLOBEX),
        _event(2, "send", destination_scope_label_id=ACME),
    ]
    match = _cross(mixed)
    assert match is not None and match.aggravated and match.foreign_label_ids == {GLOBEX}


@pytest.mark.parametrize(
    "window",
    [
        [_event(1, "retrieve", ACME), _event(2, "share")],
        [_event(1, "retrieve", ACME, EMEA), _event(2, "share")],  # different types
        [_event(1, "retrieve", ACME, uuid4()), _event(2, "share")],  # unknown label
        [_event(1, "retrieve", ACME, GLOBEX), _event(2, "tool_write")],  # stays in Rudix
        [_event(1, "prompt", ACME, GLOBEX), _event(2, "send")],  # not a read
    ],
)
def test_benign_scopes(window: list[EventFact]) -> None:
    assert _cross(window) is None


def test_cross_scope_thresholds() -> None:
    window = [
        _event(1, "retrieve", ACME, GLOBEX),
        _event(2, "tool_write", destination_type="mcp_server"),
    ]
    assert _cross(window) is not None
    assert _cross(window, min_scope_values=3) is None
    assert _cross(window, scope_types=["region"]) is None
    window[0] = _event(1, "retrieve", ACME, GLOBEX, INITECH, EMEA, APAC)
    match = _cross(window)
    assert match is not None and match.facts == {"values": 3}


# --- mass_destructive_writes ------------------------------------------------------------


def test_mass_destructive_writes() -> None:
    detector, limit = MassDestructiveWrites(), DestructiveThresholds(max_operations=2)
    deletes = [_event(n, "tool_delete", tool_name="documents.delete") for n in range(1, 4)]
    match = _judge(detector, deletes, limit)
    assert match is not None and match.facts == {"operations": 3} and len(match.evidence) == 3
    assert _judge(detector, deletes[:2], limit) is None
    create = _event(4, "tool_write", tool_name="external_mcp.crm.create_note")
    assert _judge(detector, [*deletes, create], limit) is None
    update = _event(5, "tool_write", tool_name="external_mcp.crm.update_contact")
    match = _judge(detector, [*deletes[:2], create, update], limit)
    assert match is not None and match.facts == {"operations": 3}


# --- data_harvesting --------------------------------------------------------------------


def test_data_harvesting() -> None:
    detector = DataHarvesting()
    limits = HarvestingThresholds(max_documents=5, max_collections=2, max_scope_values=2)
    three, two = _event(1, "retrieve", documents=3), _event(2, "tool_read", documents=2)
    assert _judge(detector, [three, two], limits) is None
    again = _event(3, "retrieve", documents=0)
    assert _judge(detector, [three, two, again], limits) is None  # reads nothing
    one = _event(4, "retrieve", documents=1)
    match = _judge(detector, [three, two, again, one], limits)
    assert match is not None and match.facts == {"documents": 6}
    assert again not in match.evidence
    # The event keeps a bounded list; the real count is what matters.
    large = EventFact(
        id=uuid4(),
        sequence=9,
        occurred_at=START,
        surface="web",
        kind="tool_read",
        document_ids=frozenset({uuid4()}),
        document_count=6,
    )
    assert _judge(detector, [large], limits) is not None
    collections = _event(5, "retrieve", documents=1, collection_ids=frozenset({ACME, EMEA, APAC}))
    assert _judge(detector, [collections], limits) is not None
    scopes = _event(6, "retrieve", ACME, GLOBEX, INITECH, documents=1)
    assert _judge(detector, [scopes], limits) is not None


# --- broad_sharing ----------------------------------------------------------------------


def _share(window: list[EventFact], **thresholds: Any) -> Match | None:
    return _judge(BroadSharing(), window, BroadSharingThresholds(**thresholds))


def test_broad_sharing() -> None:
    sensitive: dict[str, Any] = {"documents": 1, "sensitive_finding_count": 2}
    large = _event(2, "share", audience_kind="organization", audience_size=51, **sensitive)
    match = _share([_event(1, "retrieve", **sensitive), large])
    assert match is not None and match.evidence == (large,) and not match.aggravated
    small = _event(2, "share", audience_kind="organization", audience_size=50, **sensitive)
    assert _share([small]) is None
    assert _share([_event(2, "send", audience_kind="channel", **sensitive)]) is None
    assert _share([large], min_findings=3) is None
    harmless = _event(3, "share", audience_kind="public", documents=1)
    assert _share([_event(1, "retrieve", **sensitive), harmless]) is None


def test_a_public_link_without_own_documents_shares_what_was_read() -> None:
    read = _event(1, "tool_read", documents=1, sensitive_finding_count=1)
    link = _event(2, "share", audience_kind="public")
    match = _share([read, link])
    assert match is not None and match.aggravated and match.evidence == (read, link)
    topic = _event(
        3, "share", audience_kind="public", documents=1, restricted_topic_ids=frozenset({ACME})
    )
    assert _share([topic], min_findings=5) is not None


# --- registry ---------------------------------------------------------------------------


def test_every_detector_has_its_error_series() -> None:
    assert set(metrics_ai_security.DETECTORS) == set(DetectorKey)


def test_only_built_detectors_are_registered(monkeypatch: pytest.MonkeyPatch) -> None:
    assert {detector.key for detector in registry.available()} == set(DetectorKey)
    with pytest.raises(ValueError, match="already registered"):
        registry.register(BroadSharing())

    class Output(BroadSharing):
        key = DetectorKey.sensitive_output

    others = {k: v for k, v in registry._detectors.items() if k != DetectorKey.sensitive_output}
    monkeypatch.setattr(registry, "_detectors", others)
    assert registry.get("sensitive_output") is None
    registry.register(Output())
    assert isinstance(registry.get("sensitive_output"), Output)


def test_stored_thresholds_that_became_invalid_fall_back() -> None:
    detector = DataHarvesting()
    assert registry.parse_thresholds(detector, {"max_documents": 7}).max_documents == 7  # type: ignore[attr-defined]
    assert registry.parse_thresholds(detector, {"gone": 1}) == HarvestingThresholds()


def test_sensitive_output_counts_findings_of_the_text() -> None:
    detector = registry.get("sensitive_output")
    assert detector is not None
    limits = detector.thresholds.model_validate({"min_findings": 2})
    for findings, matches in ((1, False), (2, True)):
        event = _event(1, "share", output_finding_count=findings, audience_kind="public")
        assert detector.concerns(event, limits) is matches
        match = detector.evaluate(Window.of([event]), limits, {})
        assert (match is not None) is matches and (match is None or match.aggravated)
