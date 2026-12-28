"""Driver side of the benchmark: worker process, documents, waiting, memory sampling."""

from __future__ import annotations

import asyncio
import json
import os
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path
from statistics import mean
from typing import Any
from uuid import UUID, uuid4

from scripts.ingest_e2e.config import QUEUE, BenchConfig
from scripts.ingest_e2e.workloads import Item

BACKEND = Path(__file__).resolve().parents[2]
TERMINAL = {"indexed", "failed", "blocked", "quarantined"}


@dataclass
class Submitted:
    document_id: UUID
    name: str
    at: float


@dataclass
class MemorySampler(threading.Thread):
    """Peak resident memory of the worker's process tree (``ps``, every 100 ms)."""

    root_pid: int
    peak_tree_mb: float = 0.0
    peak_process_mb: float = 0.0
    peak_processes: int = 0
    stopped: threading.Event = field(default_factory=threading.Event)

    def __post_init__(self) -> None:
        super().__init__(daemon=True)

    __hash__ = threading.Thread.__hash__

    def run(self) -> None:
        while not self.stopped.wait(0.1):
            sizes = tree_rss_mb(self.root_pid)
            if sizes:
                self.peak_tree_mb = max(self.peak_tree_mb, sum(sizes))
                self.peak_process_mb = max(self.peak_process_mb, *sizes)
                self.peak_processes = max(self.peak_processes, len(sizes))

    def stop(self) -> None:
        self.stopped.set()
        self.join()


def tree_rss_mb(root_pid: int) -> list[float]:
    output = subprocess.run(
        ["ps", "-axo", "pid=,ppid=,rss="], capture_output=True, text=True, check=False
    ).stdout
    children: dict[int, list[int]] = {}
    rss: dict[int, float] = {}
    for line in output.splitlines():
        pid, ppid, size = (int(value) for value in line.split())
        children.setdefault(ppid, []).append(pid)
        rss[pid] = size / 1024
    found: list[float] = []
    queue = [root_pid]
    while queue:
        pid = queue.pop()
        if pid in rss:
            found.append(rss[pid])
        queue.extend(children.get(pid, []))
    return found


class Worker:
    """One prefork ``celery worker`` consuming the ingestion queue."""

    def __init__(self, config: BenchConfig, env: dict[str, str], concurrency: int) -> None:
        self._log = (Path(config.work_dir) / "worker.log").open("w")
        command = [
            *(sys.executable, "-m", "celery", "-A", "scripts.ingest_e2e.worker_app:celery_app"),
            *("worker", "-Q", QUEUE, "--concurrency", str(concurrency), "--pool", "prefork"),
            *("--loglevel", "INFO", "--without-gossip", "--without-mingle"),
        ]
        self.process = subprocess.Popen(
            command, cwd=BACKEND, env=env, stdout=self._log, stderr=subprocess.STDOUT
        )

    def wait_ready(self, timeout: float = 90.0) -> None:
        path = Path(self._log.name)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                break
            if " ready." in path.read_text(errors="replace"):
                time.sleep(2.0)  # children finish worker_process_init
                return
            time.sleep(0.2)
        raise RuntimeError(f"worker did not start, see {path}")

    def stop(self) -> None:
        self.process.send_signal(signal.SIGTERM)
        try:
            self.process.wait(timeout=30)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        self._log.close()


async def seed(factory: Any, config: BenchConfig, items: list[Item]) -> list[tuple[Any, Item]]:
    from app.models.document import Document
    from app.models.organization import Organization
    from app.models.user import User

    suffix = uuid4().hex[:12]
    async with factory() as session, session.begin():
        org = Organization(name=f"Bench {suffix}", slug=f"bench-{suffix}")
        session.add(org)
        await session.flush()
        user = User(
            organization_id=org.id,
            external_auth_id=f"bench-{suffix}",
            email=f"bench-{suffix}@example.com",
            display_name="Benchmark",
        )
        session.add(user)
        await session.flush()
        documents = []
        for item in items:
            key = f"uploads/{org.id}/{uuid4()}.{item.file_type}"
            (config.objects / Path(key).name).write_bytes(item.data)
            document = Document(
                organization_id=org.id,
                uploaded_by_user_id=user.id,
                filename=item.name,
                file_type=item.file_type,
                storage_bucket="documents",
                storage_object_key=key,
                status="uploaded",
                ingestion_source="upload",
            )
            session.add(document)
            await session.flush()
            documents.append((document, item))
    return documents


def submit(documents: list[tuple[Any, Item]]) -> list[Submitted]:
    from app.workers.document_tasks import process_document

    submitted = []
    for document, item in documents:
        now = time.time()
        process_document.apply_async(
            args=[str(document.id)],
            kwargs={
                "organization_id": str(document.organization_id),
                "user_id": str(document.uploaded_by_user_id),
            },
        )
        submitted.append(Submitted(document.id, item.name, now))
    return submitted


async def wait_indexed(factory: Any, submitted: list[Submitted], timeout: float) -> dict[str, str]:
    from sqlalchemy import select

    from app.models.document import Document

    ids = [entry.document_id for entry in submitted]
    deadline = time.monotonic() + timeout
    while True:
        async with factory() as session:
            rows = await session.execute(
                select(Document.id, Document.status).where(Document.id.in_(ids))
            )
            statuses = {str(row[0]): str(row[1]) for row in rows}
        if all(value in TERMINAL for value in statuses.values()):
            return statuses
        if time.monotonic() > deadline:
            raise TimeoutError(f"documents did not finish: {statuses}")
        await asyncio.sleep(0.05)


def read_events(config: BenchConfig, document_ids: set[str]) -> list[dict[str, Any]]:
    events = []
    for path in config.events.glob("*.jsonl"):
        for line in path.read_text().splitlines():
            record = json.loads(line)
            if record["document_id"] in document_ids:
                events.append(record)
    return sorted(events, key=lambda record: record["started"])


def summarize(submitted: list[Submitted], events: list[dict[str, Any]]) -> dict[str, Any]:
    """Latency per document (submit to the end of finalize), stage times, handoff gaps."""
    latencies: list[float] = []
    handoffs: list[float] = []
    first_waits: list[float] = []
    stages: dict[str, dict[str, float]] = {}
    for record in events:
        row = stages.setdefault(record["stage"], {"wall_s": 0.0, "statements": 0, "max_gap_s": 0.0})
        row["wall_s"] += record["ended"] - record["started"]
        row["statements"] += record["statements"]
        row["max_gap_s"] = max(row["max_gap_s"], record["max_loop_gap_s"])
    for entry in submitted:
        own = [r for r in events if r["document_id"] == str(entry.document_id)]
        own = [r for r in own if not r["stage"].startswith("graph")]
        first_waits.append(own[0]["started"] - entry.at)
        handoffs.append(sum(b["started"] - a["ended"] for a, b in pairwise(own)))
        latencies.append(own[-1]["ended"] - entry.at)
    ordered = sorted(latencies)
    return {
        "documents": len(submitted),
        "makespan_s": max(e.at + lat for e, lat in zip(submitted, latencies, strict=True))
        - submitted[0].at,
        "latency_mean_s": mean(latencies),
        "latency_p50_s": ordered[len(ordered) // 2],
        "latency_max_s": ordered[-1],
        "first_indexed_s": min(latencies),
        "start_wait_mean_s": mean(first_waits),
        "handoff_gap_mean_s": mean(handoffs),
        "statements": sum(int(row["statements"]) for row in stages.values()),
        "stages": stages,
    }


def worker_env(settings_env: dict[str, str]) -> dict[str, str]:
    path = str(BACKEND)
    return {**os.environ, **settings_env, "PYTHONPATH": path}
