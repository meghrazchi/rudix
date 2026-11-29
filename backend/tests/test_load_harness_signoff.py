"""R10-03 sign-off tools in ci/load: report rendering, failure injection, PDF fixtures.

Split from ``test_load_harness_tools.py`` to keep both files short. The fixture CSVs and
logs are written by the tests; no value here is a measurement.
"""

from __future__ import annotations

import csv
import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
LOAD_DIR = REPO_ROOT / "ci" / "load"
SIGNOFF_DOC = REPO_ROOT / "docs" / "roadmap" / "V1_0_0_PERFORMANCE_SIGNOFF.md"


def _load(name: str, relative: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, LOAD_DIR / relative)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


report = _load("rudix_load_report_signoff", "report.py")
injection = _load("rudix_load_failure_injection", "failure_injection.py")
make_pdf = _load("rudix_load_make_ingest_pdf", "make_ingest_pdf.py")

FIELDS = ["Type", "Name", "Request Count", "Failure Count", "50%", "95%"]
CHAT_STREAMS = [
    ["POST", "POST /api/v1/chat/ws-ticket", "400", "0", "20", "40"],
    ["WS", "time_to_first_event", "400", "0", "900", "2100"],
    ["WS", "full_answer", "400", "4", "6000", "13000"],
    ["", "Aggregated", "1200", "4", "300", "9000"],
]
READS = [
    ["GET", "GET /api/v1/documents", "5000", "0", "80", "210"],
    ["", "Aggregated", "6000", "0", "90", "250"],
]
INGEST = [
    ["INGEST", "upload_to_indexed", "40", "0", "60000", "95000"],
    ["", "Aggregated", "900", "0", "40", "200"],
]


def _csv(path: Path, rows: list[list[str]]) -> Path:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(FIELDS)
        writer.writerows(rows)
    return path


def _stats(tmp_path: Path, rows: list[list[str]]) -> list[dict[str, str]]:
    return report.read_locust_stats(_csv(tmp_path / "s.csv", rows))


# --- report.py signoff --------------------------------------------------------------------


def test_chat_streams_values(tmp_path: Path) -> None:
    metrics = {"pool": {"max_checked_out": 18.0, "size": 20.0}}
    values = report.signoff_values(
        "chat_streams", _stats(tmp_path, CHAT_STREAMS), metrics, users=200
    )
    assert values["chat_ttft_p95"] == {"Measured": "2.10 s", "Met?": "yes"}
    assert values["chat_full_answer_p95"] == {"Measured": "13.00 s", "Met?": "no"}
    assert values["concurrent_streams"] == {
        "Measured": "200 users; error rate 0.33%; max pool checked out 18 (pool size 20)",
        "Met?": "",
    }
    empty = report.signoff_values("chat_streams", [], {})
    assert empty["chat_ttft_p95"] == {"Measured": "n/a", "Met?": ""}
    assert "n/a users; error rate n/a" in empty["concurrent_streams"]["Measured"]


def test_other_run_values(tmp_path: Path) -> None:
    queries = {"queries_per_request": {"POST /api/v1/chat": {"p95": 11.5, "mean": 8.25}}}
    assert report.signoff_values("chat_queries", [], queries) == {
        "db_queries_per_chat": {"Measured": "p95 11.5 (mean 8.2)", "Met?": "yes"}
    }
    high = {"queries_per_request": {"POST /api/v1/chat": {"p95": 14.0}}}
    assert report.signoff_values("chat_queries", [], high)["db_queries_per_chat"]["Met?"] == "no"
    assert report.signoff_values("chat_queries", [], {})["db_queries_per_chat"]["Measured"] == "n/a"

    reads = report.signoff_values("non_llm_reads", _stats(tmp_path, READS), {})
    assert reads == {"non_llm_read_p95": {"Measured": "250 ms", "Met?": "yes"}}
    slow = [["", "Aggregated", "10", "0", "100", "400"]]
    assert (
        report.signoff_values("non_llm_reads", _stats(tmp_path, slow), {})["non_llm_read_p95"][
            "Met?"
        ]
        == "no"
    )
    assert report.signoff_values("non_llm_reads", [], {})["non_llm_read_p95"]["Measured"] == "n/a"

    ingest = report.signoff_values("ingestion_50_page_pdf", _stats(tmp_path, INGEST), {})
    assert ingest == {"ingestion_50_page_pdf_p95": {"Measured": "95.00 s", "Met?": "no"}}

    soak_metrics = {
        "pool": {"max_checked_out": 12.0},
        "series": {"covered_seconds": 86340.0, "failed_scrapes": 2},
    }
    soak = report.signoff_values("soak", _stats(tmp_path, READS), soak_metrics)
    assert soak["soak_duration"] == {"Result": "23.98 h"}
    assert soak["soak_requests"] == {"Result": "6000"}
    assert soak["soak_error_rate"] == {"Result": "0.00%"}
    assert soak["soak_p95_all"] == {"Result": "250 ms"}
    assert soak["soak_pool_max"] == {"Result": "12"}
    assert soak["soak_failed_scrapes"] == {"Result": "2"}
    bare = report.signoff_values("soak", [], {})
    assert bare["soak_duration"] == {"Result": "n/a"} and bare["soak_p95_all"] == {"Result": "n/a"}
    with pytest.raises(ValueError):
        report.signoff_values("unknown", [], {})


def test_update_rows_fills_only_named_cells_of_the_template() -> None:
    template = SIGNOFF_DOC.read_text(encoding="utf-8")
    values = {"chat_ttft_p95": {"Measured": "2.10 s", "Met?": "yes"}}
    updated = report.update_rows(template, values, "run-7")
    changed = [
        (old, new)
        for old, new in zip(template.split("\n"), updated.split("\n"), strict=True)
        if old != new
    ]
    assert len(changed) == 1
    row = [c.strip() for c in changed[0][1].strip("|").split("|")]
    assert row[2:6] == ["2.10 s", "profile `target`, run `chat_streams`", "run-7", "yes"]
    with pytest.raises(ValueError, match="rows not found: nope"):
        report.update_rows(template, {"nope": {"Measured": "x"}}, "r")
    piped = report.update_rows(template, {"rpo_rto": {"Measured": "a | b"}}, "r")
    assert "a / b" in piped


def test_signoff_cli_updates_prints_and_reports_errors(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    doc = tmp_path / "signoff.md"
    doc.write_text(SIGNOFF_DOC.read_text(encoding="utf-8"), encoding="utf-8")
    stats = _csv(tmp_path / "target_chat_streams_stats.csv", CHAT_STREAMS)
    metrics = tmp_path / "m.json"
    metrics.write_text(json.dumps({"pool": {"max_checked_out": 3, "size": 5}}), encoding="utf-8")
    base = ["signoff", "--run", "chat_streams", "--stats", str(stats), "--run-id", "r1"]
    assert report.main([*base, "--metrics", str(metrics), "--users", "200"]) == 0
    assert json.loads(capsys.readouterr().out)["chat_ttft_p95"]["Met?"] == "yes"
    assert report.main([*base, "--update", str(doc)]) == 0
    assert "| 2.10 s |" in doc.read_text(encoding="utf-8")

    log = tmp_path / "failures.json"
    log.write_text(
        json.dumps(
            {
                "actions": [
                    {
                        "action": "kill_worker",
                        "offset_seconds": 60,
                        "status": "executed",
                        "returncodes": [0],
                    },
                    {"action": "restart_redis", "offset_seconds": 90.5, "status": "planned"},
                ]
            }
        ),
        encoding="utf-8",
    )
    argv = ["signoff", "--injection-log", str(log), "--run-id", "r2", "--update", str(doc)]
    assert report.main(argv) == 0
    text = doc.read_text(encoding="utf-8")
    assert "| Kill one worker (`kill_worker`) | +60s | executed | 0 |" in text
    assert "| Restart Redis (`restart_redis`) | +90.5s | planned | none |" in text

    other = tmp_path / "other.md"
    other.write_text("# no tables\n", encoding="utf-8")
    assert report.main([*base, "--update", str(other)]) == 2
    assert "rows not found" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        report.main(["signoff", "--run-id", "r"])


# --- failure_injection.py -----------------------------------------------------------------


@pytest.fixture
def no_processes(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    spawned: list[Any] = []

    def _refuse(*args: Any, **kwargs: Any) -> Any:
        spawned.append(args)
        raise AssertionError("a process was spawned")

    for name in ("run", "Popen", "call", "check_call", "check_output"):
        monkeypatch.setattr(subprocess, name, _refuse)
    return spawned


def test_default_plans_and_never_spawns(
    no_processes: list[Any], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    log = tmp_path / "plan.json"
    argv = ["--target", "compose", "--duration-seconds", "700", "--log", str(log)]
    assert injection.main(argv) == 0
    out = capsys.readouterr().out
    assert "PLAN ONLY" in out and "docker kill rudix-api-1" in out
    payload = json.loads(log.read_text(encoding="utf-8"))
    assert payload["mode"] == "plan"
    assert [a["action"] for a in payload["actions"]] == list(injection.ACTIONS)
    assert [a["offset_seconds"] for a in payload["actions"]] == [100, 200, 300, 400, 500, 600]
    assert {a["status"] for a in payload["actions"]} == {"planned"}
    qdrant = payload["actions"][4]
    assert qdrant["recovery"] == [["docker", "compose", "-p", "rudix", "start", "qdrant"]]
    assert qdrant["recovery_offset_seconds"] == 800

    k8s = ["--target", "kubernetes", "--duration-seconds", "70", "--log", str(log)]
    assert injection.main([*k8s, "--namespace", "rudix-stage"]) == 0
    actions = json.loads(log.read_text(encoding="utf-8"))["actions"]
    assert actions[0]["commands"][0][:3] == ["kubectl", "-n", "rudix-stage"]
    assert "app.kubernetes.io/component=worker-ingest" in actions[1]["commands"][0]
    assert [a["status"] for a in actions[2:]] == ["manual"] * 4
    assert no_processes == []


@pytest.mark.parametrize(
    "extra",
    [
        ["--target", "compose", "--execute"],
        ["--target", "kubernetes", "--execute", "--project", "p"],
        ["--target", "compose", "--offset", "kill_worker=9999"],
        ["--target", "compose", "--offset", "unknown=1"],
        ["--target", "compose", "--command", "kill_worker"],
        ["--target", "compose", "--recovery-seconds", "-1"],
    ],
)
def test_usage_errors_exit_two_without_processes(
    extra: list[str], no_processes: list[Any], tmp_path: Path
) -> None:
    with pytest.raises(SystemExit) as excinfo:
        injection.main([*extra, "--duration-seconds", "100", "--log", str(tmp_path / "l.json")])
    assert excinfo.value.code == 2
    assert no_processes == []


class FakeRunner:
    def __init__(self, fail: set[str] | None = None, stdout: str = "") -> None:
        self.calls: list[list[str]] = []
        self.fail = fail or set()
        self.stdout = stdout

    def __call__(self, argv: list[str]) -> subprocess.CompletedProcess[str]:
        self.calls.append(argv)
        code = 1 if any(word in self.fail for word in argv) else 0
        return subprocess.CompletedProcess(argv, code, stdout=self.stdout, stderr="")


def test_execute_runs_in_offset_order_with_recoveries(tmp_path: Path) -> None:
    steps = injection.build_schedule(
        target="compose",
        duration=70,
        scope="loadproj",
        offsets={"kill_api_replica": 65},
        overrides={"failover_postgres": "pg-failover --cluster main"},
        recovery_seconds=5,
    )
    runner, now, logged = FakeRunner(fail={"redis"}), [0.0], []

    def sleep(seconds: float) -> None:
        now[0] += seconds

    ok = injection.execute(
        steps, log=lambda: logged.append(1), runner=runner, sleep=sleep, clock=lambda: now[0]
    )
    assert ok is False
    by_name = {step.action: step for step in steps}
    assert by_name["restart_redis"].status == "failed"
    assert by_name["kill_worker"].status == "executed" and by_name["kill_worker"].executed_at
    assert ["pg-failover", "--cluster", "main"] in runner.calls
    assert runner.calls[-1] == ["docker", "kill", "loadproj-api-1"]
    assert ["docker", "compose", "-p", "loadproj", "unpause", "rabbitmq"] in runner.calls
    assert len(logged) == 8  # six actions and two recoveries
    assert now[0] == 65


def test_kubernetes_kill_uses_the_first_pod(tmp_path: Path) -> None:
    steps = injection.build_schedule(target="kubernetes", duration=10, scope="ns")
    kill = next(step for step in steps if step.action == "kill_api_replica")
    runner = FakeRunner(stdout="pod/rudix-api-abc\npod/rudix-api-def\n")
    assert injection.run_commands(kill.commands, runner) == [0, 0]
    assert runner.calls[1] == ["kubectl", "-n", "ns", "delete", "pod/rudix-api-abc", "--wait=false"]
    assert injection.run_commands(kill.commands, FakeRunner(stdout="")) == [0, 1]
    assert injection.run_commands(kill.commands, FakeRunner(fail={"get"})) == [1]


def test_recovery_failure_and_cli_execute(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    steps = injection.build_schedule(
        target="compose", duration=10, scope="p", recoveries={"lose_qdrant_node": "false-cmd"}
    )
    runner = FakeRunner(fail={"false-cmd"})
    assert not injection.execute(steps, log=lambda: None, runner=runner, sleep=lambda s: None)
    assert next(s for s in steps if s.action == "lose_qdrant_node").status == "recovery_failed"
    assert "  false-cmd" in injection.render(steps)

    log = tmp_path / "exec.json"
    argv = [
        "--target",
        "compose",
        "--project",
        "p",
        "--duration-seconds",
        "7",
        "--recovery-seconds",
        "0",
        "--log",
        str(log),
        "--execute",
    ]
    assert injection.main(argv, runner=FakeRunner(), sleep=lambda s: None) == 0
    payload = json.loads(log.read_text(encoding="utf-8"))
    assert payload["mode"] == "execute"
    assert {a["status"] for a in payload["actions"]} == {"executed"}
    assert injection.main(argv, runner=FakeRunner(fail={"redis"}), sleep=lambda s: None) == 1


def test_real_runner_calls_subprocess_run(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[Any] = []

    def _fake_run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        seen.append((command, kwargs))
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", _fake_run)
    assert injection._run(["echo", "x"]).returncode == 0
    assert seen[0][1]["check"] is False and seen[0][1]["timeout"] == 120


def test_build_schedule_rejects_unknown_target() -> None:
    with pytest.raises(ValueError):
        injection.build_schedule(target="nomad", duration=10, scope="x")


# --- make_ingest_pdf.py -------------------------------------------------------------------


def test_build_pdf_has_the_requested_pages_and_a_valid_xref(tmp_path: Path) -> None:
    body = make_pdf.build_pdf(50, "marker-1")
    assert body.startswith(b"%PDF-1.4") and body.rstrip().endswith(b"%%EOF")
    assert body.count(b"/Type /Page ") == 50 and b"/Count 50" in body
    xref = int(body.rsplit(b"startxref\n", 1)[1].split(b"\n", 1)[0])
    assert body[xref : xref + 4] == b"xref"
    entries = body[xref:].split(b"\n")[3:5]
    first_offset = int(entries[0].split()[0])
    assert body[first_offset : first_offset + 7] == b"1 0 obj"
    assert make_pdf.build_pdf(1, "a") != make_pdf.build_pdf(1, "b")
    assert b"\\(x\\)" in make_pdf.page_stream(1, "(x)")
    with pytest.raises(ValueError):
        make_pdf.build_pdf(0, "x")

    out = tmp_path / "pdfs"
    assert make_pdf.main(["--pages", "2", "--count", "3", "--out-dir", str(out)]) == 0
    assert sorted(p.name for p in out.iterdir()) == [
        "ingest-000.pdf",
        "ingest-001.pdf",
        "ingest-002.pdf",
    ]
    with pytest.raises(SystemExit):
        make_pdf.main(["--pages", "0", "--out-dir", str(out)])
