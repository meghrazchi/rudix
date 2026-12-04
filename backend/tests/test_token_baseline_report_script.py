"""``scripts/token_baseline_report.py`` (1.2.0, R12-01)."""

from __future__ import annotations

import importlib.util
import json
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.organization import Organization
from app.models.usage import UsageEvent

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "token_baseline_report.py"
NOW = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)


def _load() -> Any:
    spec = importlib.util.spec_from_file_location("script_token_baseline", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


script = _load()


def _stage(prompt: int, completion: int, cost: float | None, **extra: Any) -> dict[str, Any]:
    return {
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "cost_usd": cost,
        **extra,
    }


def test_percentile_and_helpers() -> None:
    assert script.percentile([], 0.5) == 0.0
    assert script.percentile([5], 0.95) == 5.0
    assert script.percentile([1, 2, 3, 4], 0.5) == 2.0
    assert script.percentile([1, 2, 3, 4], 0.95) == 4.0
    assert script._number(True) == 0.0
    assert script._number("3") == 0.0
    assert script._number(-2) == 0.0
    assert script._number(2) == 2.0


def test_aggregate_per_stage_and_question() -> None:
    baseline = script.aggregate(
        [
            {
                "stage_costs": {
                    "rerank": _stage(1000, 50, 0.002, cached_tokens=400, calls=3),
                    "generate": _stage(2000, 300, 0.01, calls=1),
                    "junk": "skipped",
                }
            },
            {"stage_costs": {"generate": _stage(1000, 100, 0.005)}},  # no calls: one
            {"stage_costs": {"retrieve": _stage(5, 0, None, calls=0)}},  # cache hits
            {"stage_costs": {}},
            {},
        ]
    )
    assert baseline.questions == 5
    assert baseline.unrecorded == 2
    assert baseline.question_tokens == [3350.0, 1100.0, 5.0]
    assert baseline.question_calls == [4.0, 1.0, 0.0]
    assert baseline.stages["retrieve"].calls == [0.0]
    rerank = baseline.stages["rerank"]
    assert rerank.cache_hit_rate == pytest.approx(0.4)
    assert baseline.stages["generate"].calls == [1.0, 1.0]
    assert baseline.stages["generate"].cache_hit_rate == 0.0
    assert script.StageStats().cache_hit_rate == 0.0


def test_accuracy_metrics() -> None:
    assert script.accuracy_metrics(None) == {}
    assert script.accuracy_metrics({"evaluation_summary": "x"}) == {}
    summary = {"b": 0.5, "a": 1, "flag": True, "text": "n"}
    assert script.accuracy_metrics({"evaluation_summary": summary}) == {"a": 1.0, "b": 0.5}


def test_render_with_and_without_accuracy() -> None:
    baseline = script.aggregate([{"stage_costs": {"generate": _stage(10, 5, 0.001)}}])
    window = (NOW.date(), NOW.date())
    text = script.render(baseline, label="L", window=window, accuracy={}, generated_at=NOW)
    assert "| generate | 1 | 15 | 15 |" in text
    assert "No accuracy report was given" in text
    assert "Label: L." in text
    with_accuracy = script.render(
        baseline, label="L", window=window, accuracy={"faithfulness": 0.91}, generated_at=NOW
    )
    assert "| faithfulness | 0.91 |" in with_accuracy


def test_resolve_window() -> None:
    today = NOW.date()
    assert script._resolve_window(None, None, today) == (today, today)
    with pytest.raises(ValueError, match="must not be after"):
        script._resolve_window(today, today.replace(day=1), today)


def test_drive_questions_posts_each_question(tmp_path: Path) -> None:
    path = tmp_path / "q.json"
    path.write_text(
        json.dumps({"questions": [{"question": "a?"}, {"id": 1}, "x", {"question": "b?"}]})
    )
    calls: list[tuple[str, str, dict[str, Any]]] = []
    count = script.drive_questions(path, "http://api/v1/", "tok", lambda *a: calls.append(a))
    assert count == 2
    assert calls == [
        ("http://api/v1/chat", "tok", {"question": "a?"}),
        ("http://api/v1/chat", "tok", {"question": "b?"}),
    ]


def test_http_post_sends_bearer_json(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    class _Response:
        def __enter__(self) -> _Response:
            return self

        def __exit__(self, *_: object) -> None:
            return None

        def read(self) -> bytes:
            return b""

    def _urlopen(request: Any, timeout: int) -> _Response:
        seen["request"] = request
        seen["timeout"] = timeout
        return _Response()

    monkeypatch.setattr(script.urllib.request, "urlopen", _urlopen)
    script._http_post("http://api/chat", "tok", {"question": "q"})
    request = seen["request"]
    assert request.get_header("Authorization") == "Bearer tok"
    assert json.loads(request.data) == {"question": "q"}


async def _seed(db_session: AsyncSession, org_id: Any, other_org_id: Any) -> None:
    for org in (org_id, other_org_id):
        db_session.add(Organization(id=org, name=f"org-{org}", slug=f"slug-{org}"))
    await db_session.flush()
    db_session.add_all(
        [
            UsageEvent(
                organization_id=org_id,
                event_type="chat.completion",
                metadata_json={"stage_costs": {"generate": _stage(100, 10, 0.01)}},
                created_at=NOW,
            ),
            UsageEvent(  # another organization: never counted
                organization_id=other_org_id,
                event_type="chat.completion",
                metadata_json={"stage_costs": {"generate": _stage(9999, 10, 1.0)}},
                created_at=NOW,
            ),
            UsageEvent(  # another event type
                organization_id=org_id,
                event_type="document.indexed",
                metadata_json={},
                created_at=NOW,
            ),
            UsageEvent(  # outside the window
                organization_id=org_id,
                event_type="chat.completion",
                metadata_json={},
                created_at=datetime(2026, 11, 1, tzinfo=UTC),
            ),
        ]
    )
    await db_session.commit()


@pytest.mark.asyncio
async def test_run_writes_report_for_one_organization(
    db_session: AsyncSession, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    org_id, other_org_id = uuid4(), uuid4()
    await _seed(db_session, org_id, other_org_id)

    @asynccontextmanager
    async def factory() -> AsyncIterator[AsyncSession]:
        yield db_session

    report = tmp_path / "acc.json"
    report.write_text(json.dumps({"evaluation_summary": {"faithfulness": 0.9}}))
    output = tmp_path / "baseline.md"
    code = await script.run(
        [
            "--organization-id", str(org_id),
            "--from", "2026-12-03",
            "--to", "2026-12-03",
            "--accuracy-report", str(report),
            "--output", str(output),
        ],
        session_factory=factory,
        now=lambda: NOW,
    )  # fmt: skip
    assert code == 0
    text = output.read_text()
    assert "Completed questions: 1 " in text
    assert "| generate | 1 | 110 | 110 |" in text
    assert "9999" not in text
    assert "| faithfulness | 0.9 |" in text
    assert "questions=1" in capsys.readouterr().out


@pytest.mark.asyncio
async def test_run_drives_questions_and_validates_input(
    db_session: AsyncSession, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    @asynccontextmanager
    async def factory() -> AsyncIterator[AsyncSession]:
        yield db_session

    org = str(uuid4())
    questions = tmp_path / "q.json"
    questions.write_text(json.dumps({"questions": [{"question": "a?"}]}))
    base = ["--organization-id", org, "--output", str(tmp_path / "o.md")]

    monkeypatch.delenv("RUDIX_API_BASE_URL", raising=False)
    monkeypatch.delenv("RUDIX_API_TOKEN", raising=False)
    missing = await script.run([*base, "--questions", str(questions)], session_factory=factory)
    assert missing == 2

    monkeypatch.setenv("RUDIX_API_BASE_URL", "http://api/v1")
    monkeypatch.setenv("RUDIX_API_TOKEN", "tok")
    posted: list[Any] = []
    code = await script.run(
        [*base, "--questions", str(questions)],
        session_factory=factory,
        post=lambda *a: posted.append(a),
        now=lambda: NOW,
    )
    assert code == 0 and len(posted) == 1
    assert "No accuracy report" in (tmp_path / "o.md").read_text()

    reversed_window = await script.run(
        [*base, "--from", "2026-12-04", "--to", "2026-12-03"], session_factory=factory
    )
    assert reversed_window == 2


def test_main_runs_the_event_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _run(argv: Any = None) -> int:
        return 7

    monkeypatch.setattr(script, "run", _run)
    assert script.main([]) == 7
