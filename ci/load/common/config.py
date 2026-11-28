"""Environment-driven configuration for the load harness.

Every value comes from the environment so no host, account, or organization is hard-coded:

* ``RUDIX_LOAD_BASE_URL``: API origin, for example ``http://localhost:8000``.
* ``RUDIX_LOAD_EMAIL`` / ``RUDIX_LOAD_PASSWORD``: the seeded load-test account.
* ``RUDIX_LOAD_ORG_ID``: optional ``X-Organization-ID`` header value.
* ``RUDIX_LOAD_SCENARIO_WEIGHTS``: ``name=weight`` pairs, comma separated.
* ``RUDIX_LOAD_QUESTIONS_FILE``: optional file with one question per line.
* ``RUDIX_LOAD_PROFILE``: ``baseline`` (default), ``target`` or ``soak`` (R10-03). A profile
  sets the scenario mix and the users, spawn rate, and duration of each run; explicit
  ``RUDIX_LOAD_SCENARIO_WEIGHTS`` still win over the profile's mix.
* ``RUDIX_LOAD_API_REPLICAS``: API replicas behind the base URL (default 1); the ``target``
  and ``soak`` user counts are per replica.
* ``RUDIX_LOAD_INGEST_FILE``: optional PDF (or a directory of them) that ``upload_ingest``
  uploads instead of its generated TXT file; the ``target`` profile needs a 50-page PDF here.

Print a profile's commands (nothing runs)::

    RUDIX_LOAD_PROFILE=target python3 ci/load/common/config.py
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

API_PREFIX = "/api/v1"

SCENARIO_NAMES: tuple[str, ...] = (
    "chat_ws",
    "chat_http",
    "documents_list",
    "upload_ingest",
    "admin_dashboard",
)

DEFAULT_WEIGHTS: dict[str, int] = {
    "chat_ws": 3,
    "chat_http": 1,
    "documents_list": 4,
    "upload_ingest": 1,
    "admin_dashboard": 1,
}

DEFAULT_QUESTIONS: tuple[str, ...] = (
    "What is the refund policy?",
    "Summarize the onboarding checklist.",
    "Which teams own the incident response process?",
    "What are the data retention rules?",
    "How do I request access to a document collection?",
)


USER_CLASS_NAMES: dict[str, str] = {
    "chat_ws": "ChatWsUser",
    "chat_http": "ChatHttpUser",
    "documents_list": "DocumentsListUser",
    "upload_ingest": "UploadIngestUser",
    "admin_dashboard": "AdminDashboardUser",
}


@dataclass(frozen=True)
class ProfileRun:
    """One Locust invocation of a profile. ``users`` is per API replica."""

    name: str
    scenarios: tuple[str, ...]
    users: int
    spawn_rate: float
    duration_seconds: int
    metrics_interval_seconds: float = 2.0
    targets: tuple[str, ...] = ()
    needs_ingest_file: bool = False
    full_history: bool = False


@dataclass(frozen=True)
class LoadProfile:
    name: str
    description: str
    runs: tuple[ProfileRun, ...]
    weights: dict[str, int] = field(default_factory=lambda: dict(DEFAULT_WEIGHTS))


PROFILES: dict[str, LoadProfile] = {
    "baseline": LoadProfile(
        name="baseline",
        description="R03-09 baseline: each scenario on its own (V0_3_0_LOAD_BASELINE.md)",
        runs=(
            ProfileRun("upload_ingest", ("upload_ingest",), 5, 1, 600),
            ProfileRun("documents_list", ("documents_list",), 50, 10, 300),
            ProfileRun("admin_dashboard", ("admin_dashboard",), 5, 1, 300),
            ProfileRun("chat_http", ("chat_http",), 20, 2, 600),
            ProfileRun("chat_ws", ("chat_ws",), 50, 5, 600),
        ),
    ),
    "target": LoadProfile(
        name="target",
        description="R10-03 target scale: the docs/26 section 4.6 targets, one run each",
        runs=(
            ProfileRun(
                "chat_streams",
                ("chat_ws",),
                200,
                10,
                1800,
                5.0,
                ("concurrent_streams", "chat_ttft_p95", "chat_full_answer_p95"),
            ),
            ProfileRun("chat_queries", ("chat_http",), 50, 5, 600, 5.0, ("db_queries_per_chat",)),
            ProfileRun(
                "non_llm_reads",
                ("documents_list", "admin_dashboard"),
                100,
                10,
                900,
                5.0,
                ("non_llm_read_p95",),
            ),
            ProfileRun(
                "ingestion_50_page_pdf",
                ("upload_ingest",),
                5,
                1,
                1800,
                5.0,
                ("ingestion_50_page_pdf_p95",),
                needs_ingest_file=True,
            ),
        ),
        weights={
            "chat_ws": 1,
            "chat_http": 1,
            "documents_list": 4,
            "upload_ingest": 1,
            "admin_dashboard": 1,
        },
    ),
    "soak": LoadProfile(
        name="soak",
        description="R10-03 soak: the steady mix for 24 hours, metrics sampled every minute",
        runs=(
            ProfileRun(
                "soak",
                SCENARIO_NAMES,
                50,
                5,
                24 * 3600,
                60.0,
                ("soak_24h",),
                full_history=True,
            ),
        ),
    ),
}


def load_profile(name: str | None) -> LoadProfile:
    key = (name or "baseline").strip().lower() or "baseline"
    if key not in PROFILES:
        raise ValueError(f"unknown RUDIX_LOAD_PROFILE {name!r}; use one of {sorted(PROFILES)}")
    return PROFILES[key]


def _duration(seconds: int) -> str:
    return f"{seconds // 3600}h" if seconds % 3600 == 0 else f"{seconds}s"


def run_commands(
    profile: LoadProfile,
    run: ProfileRun,
    *,
    base_url: str,
    replicas: int = 1,
    results_dir: str = "ci/load/results",
) -> list[str]:
    """The ``collect_metrics.py`` and Locust commands of one run (printed, never run)."""
    prefix = f"{results_dir}/{profile.name}_{run.name}"
    classes = " ".join(USER_CLASS_NAMES[name] for name in run.scenarios)
    metrics = (
        f"python3 ci/load/collect_metrics.py run {base_url}/metrics "
        f"--duration-seconds {run.duration_seconds} "
        f"--interval-seconds {run.metrics_interval_seconds:g} "
        f"--samples-out {prefix}_samples.jsonl --out {prefix}_metrics.json &"
    )
    locust = (
        f"RUDIX_LOAD_PROFILE={profile.name} backend/.venv/bin/locust -f ci/load/locustfile.py "
        f"--headless --only-summary -u {run.users * replicas} -r {run.spawn_rate:g} "
        f"-t {_duration(run.duration_seconds)} --csv {prefix}"
        f"{' --csv-full-history' if run.full_history else ''} {classes}; wait"
    )
    return [metrics, locust]


def render_plan(config: LoadConfig) -> str:
    profile = config.profile
    lines = [f"# profile {profile.name}: {profile.description}"]
    lines.append(f"# API replicas: {config.api_replicas}; users below are already multiplied")
    lines.append("mkdir -p ci/load/results")
    for run in profile.runs:
        lines.append(f"# run {run.name}: targets {', '.join(run.targets) or 'baseline'}")
        if run.needs_ingest_file and not config.ingest_file:
            lines.append("# set RUDIX_LOAD_INGEST_FILE to a 50-page PDF (or a directory) first")
        lines.extend(
            run_commands(profile, run, base_url=config.base_url, replicas=config.api_replicas)
        )
    return "\n".join(lines) + "\n"


def ingest_files(path: str | None) -> tuple[Path, ...]:
    """``RUDIX_LOAD_INGEST_FILE``: one file, or the files of a directory (sorted)."""
    if not path:
        return ()
    target = Path(path)
    if target.is_dir():
        files = tuple(sorted(p for p in target.iterdir() if p.is_file()))
    elif target.is_file():
        files = (target,)
    else:
        raise ValueError(f"RUDIX_LOAD_INGEST_FILE does not exist: {path}")
    if not files:
        raise ValueError(f"RUDIX_LOAD_INGEST_FILE directory is empty: {path}")
    return files


UPLOAD_MIME_TYPES = {
    ".pdf": "application/pdf",
    ".txt": "text/plain",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}


def upload_payload(files: tuple[Path, ...], index: int, marker: str) -> tuple[str, bytes, str]:
    """(file name, body, MIME type) of the ``index``-th upload from ``files`` (cycled).

    The name carries the run marker; the body is the file as provided, so duplicate
    detection sees repeated bytes when one file is uploaded twice (see the README).
    """
    path = files[index % len(files)]
    mime = UPLOAD_MIME_TYPES.get(path.suffix.lower(), "application/octet-stream")
    return f"load-{marker}{path.suffix.lower()}", path.read_bytes(), mime


def parse_weights(raw: str | None, base: Mapping[str, int] | None = None) -> dict[str, int]:
    """Parse ``chat_ws=3,documents_list=1``; unknown names and bad values raise."""
    weights = dict(DEFAULT_WEIGHTS if base is None else base)
    if not raw or not raw.strip():
        return weights
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        name, sep, value = part.partition("=")
        name = name.strip()
        if not sep or name not in SCENARIO_NAMES:
            raise ValueError(f"invalid scenario weight entry: {part!r}")
        weight = int(value.strip())
        if weight < 0:
            raise ValueError(f"scenario weight must be >= 0: {part!r}")
        weights[name] = weight
    return weights


def load_questions(path: str | None) -> tuple[str, ...]:
    if not path:
        return DEFAULT_QUESTIONS
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    questions = tuple(line.strip() for line in lines if line.strip() and not line.startswith("#"))
    return questions or DEFAULT_QUESTIONS


@dataclass(frozen=True)
class LoadConfig:
    base_url: str
    email: str
    password: str
    org_id: str | None
    weights: dict[str, int] = field(default_factory=lambda: dict(DEFAULT_WEIGHTS))
    questions: tuple[str, ...] = DEFAULT_QUESTIONS
    ingest_timeout_seconds: float = 300.0
    ws_answer_timeout_seconds: float = 120.0
    profile: LoadProfile = field(default_factory=lambda: PROFILES["baseline"])
    api_replicas: int = 1
    ingest_file: str | None = None

    @property
    def ws_base_url(self) -> str:
        if self.base_url.startswith("https://"):
            return "wss://" + self.base_url[len("https://") :]
        if self.base_url.startswith("http://"):
            return "ws://" + self.base_url[len("http://") :]
        return self.base_url


def load_config(env: Mapping[str, str] | None = None) -> LoadConfig:
    source = os.environ if env is None else env
    profile = load_profile(source.get("RUDIX_LOAD_PROFILE"))
    replicas = int(source.get("RUDIX_LOAD_API_REPLICAS", "1"))
    if replicas < 1:
        raise ValueError("RUDIX_LOAD_API_REPLICAS must be at least 1")
    ingest_file = source.get("RUDIX_LOAD_INGEST_FILE") or None
    ingest_files(ingest_file)  # fail fast on a wrong path
    return LoadConfig(
        base_url=source.get("RUDIX_LOAD_BASE_URL", "http://localhost:8000").rstrip("/"),
        email=source.get("RUDIX_LOAD_EMAIL", ""),
        password=source.get("RUDIX_LOAD_PASSWORD", ""),
        org_id=source.get("RUDIX_LOAD_ORG_ID") or None,
        weights=parse_weights(source.get("RUDIX_LOAD_SCENARIO_WEIGHTS"), profile.weights),
        questions=load_questions(source.get("RUDIX_LOAD_QUESTIONS_FILE")),
        ingest_timeout_seconds=float(source.get("RUDIX_LOAD_INGEST_TIMEOUT_SECONDS", "300")),
        ws_answer_timeout_seconds=float(source.get("RUDIX_LOAD_WS_TIMEOUT_SECONDS", "120")),
        profile=profile,
        api_replicas=replicas,
        ingest_file=ingest_file,
    )


if __name__ == "__main__":
    import sys

    sys.stdout.write(render_plan(load_config()))
