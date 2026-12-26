"""End-to-end ingestion benchmark: upload dispatch to ``indexed``, no external provider.

    python scripts/ingest_e2e_benchmark.py --label before \
        --database-url postgresql+asyncpg://postgres:postgres@127.0.0.1:55432/rudix_bench

A real prefork Celery worker runs the real tasks against a real, already migrated PostgreSQL
database. Embeddings and Qdrant are stubs with an explicit latency (``--embed-latency-ms``,
``--qdrant-latency-ms``), object storage is a directory, and messages travel through kombu's
filesystem transport (polled every ``--broker-poll-ms``). For each workload the report has the
latency per document, the time between stages (handoff gap), wall time and SQL statements per
stage, the longest event-loop gap, and the peak memory of the worker's process tree. Results
go to a JSON file under ``--output-dir``; ``--table`` prints several of them side by side.
The numbers describe the machine and the latencies given, never a production deployment.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path
from statistics import median
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.ingest_e2e.config import BenchConfig, benchmark_env
from scripts.ingest_e2e.report import render_table
from scripts.ingest_e2e.workloads import WORKLOADS, load


def _arguments() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--label", default="run")
    parser.add_argument("--database-url", default=os.environ.get("TEST_DATABASE_URL", ""))
    parser.add_argument("--workload", action="append", choices=sorted(WORKLOADS))
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--concurrency", type=int, default=2, help="prefork worker processes")
    parser.add_argument("--embed-latency-ms", type=float, default=300.0)
    parser.add_argument("--embed-latency-per-text-ms", type=float, default=0.0)
    parser.add_argument("--qdrant-latency-ms", type=float, default=5.0)
    parser.add_argument("--broker-poll-ms", type=float, default=10.0)
    parser.add_argument("--timeout", type=float, default=600.0)
    parser.add_argument("--output-dir", type=Path, default=Path("benchmark-results"))
    parser.add_argument("--single", nargs=2, help=argparse.SUPPRESS)
    parser.add_argument("--table", nargs="+", type=Path, help="print result files side by side")
    return parser


def _median_run(runs: list[dict[str, Any]]) -> dict[str, Any]:
    """The run whose mean latency is the median (its stage split stays consistent)."""
    middle = median(sorted(run["latency_mean_s"] for run in runs))
    return min(runs, key=lambda run: abs(run["latency_mean_s"] - middle))


def _in_own_process(name: str, argv: list[str]) -> dict[str, Any]:
    """Each workload gets a fresh driver, worker, and broker folder."""
    with tempfile.NamedTemporaryFile(suffix=".json") as result:
        command = [sys.executable, __file__, *argv, "--single", name, result.name]
        subprocess.run(command, check=True)
        return dict(json.loads(Path(result.name).read_text()))


def _run_workload(name: str, args: argparse.Namespace, database_url: str) -> dict[str, Any]:
    from scripts.ingest_e2e import driver

    runs = []
    with tempfile.TemporaryDirectory(prefix="rudix-bench-") as work_dir:
        config = BenchConfig(
            work_dir=work_dir,
            embed_latency_ms=args.embed_latency_ms,
            embed_latency_per_text_ms=args.embed_latency_per_text_ms,
            qdrant_latency_ms=args.qdrant_latency_ms,
            broker_poll_ms=args.broker_poll_ms,
        )
        config.prepare()
        env = benchmark_env(config, database_url)
        os.environ.update(env)
        worker = driver.Worker(config, driver.worker_env(env), args.concurrency)
        try:
            worker.wait_ready()
            _warm_up(config, driver)
            for _ in range(args.repeats):
                runs.append(_one_run(name, config, driver, worker.process.pid, args.timeout))
        except Exception:
            args.output_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy(Path(work_dir) / "worker.log", args.output_dir / "ingest-e2e-failed.log")
            raise
        finally:
            worker.stop()
    result = _median_run(runs)
    result["repeats"] = len(runs)
    result["latency_mean_all_s"] = [round(run["latency_mean_s"], 3) for run in runs]
    return result


def _warm_up(config: BenchConfig, driver: Any) -> None:
    """Every child imports, connects, and loads the tokenizer before the first measured run."""
    from scripts.ingest_e2e.workloads import corpus

    _measure([corpus("txt_long.txt"), corpus("scan_en_3p.pdf")] * 3, config, driver, 120.0)


def _measure(items: list[Any], config: BenchConfig, driver: Any, timeout: float) -> dict[str, Any]:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

    import app.models  # noqa: F401
    from app.workers.celery_app import celery_app
    from scripts.ingest_e2e.broker import use_filesystem_broker

    use_filesystem_broker(celery_app, config)

    async def _go() -> dict[str, Any]:
        engine = create_async_engine(os.environ["DATABASE_URL"])
        factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
        try:
            documents = await driver.seed(factory, config, items)
            submitted = driver.submit(documents)
            statuses = await driver.wait_indexed(factory, submitted, timeout)
        finally:
            await engine.dispose()
        failed = [key for key, value in statuses.items() if value != "indexed"]
        if failed:
            raise RuntimeError(f"{len(failed)} documents were not indexed")
        await asyncio.sleep(0.3)  # the last stage line is written after the status commit
        events = driver.read_events(config, {str(s.document_id) for s in submitted})
        return dict(driver.summarize(submitted, events))

    return asyncio.run(_go())


def _one_run(name: str, config: BenchConfig, driver: Any, pid: int, timeout: float) -> Any:
    sampler = driver.MemorySampler(pid)
    sampler.start()
    try:
        result = _measure(load(name), config, driver, timeout)
    finally:
        sampler.stop()
    result["peak_tree_mb"] = sampler.peak_tree_mb
    result["peak_process_mb"] = sampler.peak_process_mb
    result["peak_processes"] = sampler.peak_processes
    return result


def main(argv: Sequence[str] | None = None) -> int:
    parser = _arguments()
    args = parser.parse_args(argv)
    if args.table:
        print(render_table([json.loads(path.read_text()) for path in args.table]))
        return 0
    if not args.database_url:
        parser.error("--database-url (or TEST_DATABASE_URL) is required")
    if args.single:
        name, path = args.single
        Path(path).write_text(json.dumps(_run_workload(name, args, args.database_url)))
        return 0
    results = {}
    arguments = list(sys.argv[1:] if argv is None else argv)
    for name in args.workload or list(WORKLOADS):
        results[name] = _in_own_process(name, arguments)
        print(f"{name}: mean {results[name]['latency_mean_s']:.2f} s", file=sys.stderr)
    payload = {
        "label": args.label,
        "machine": f"{platform.machine()} {os.cpu_count()} cores {platform.system()}",
        "python": platform.python_version(),
        "parameters": {
            "concurrency": args.concurrency,
            "embed_latency_ms": args.embed_latency_ms,
            "embed_latency_per_text_ms": args.embed_latency_per_text_ms,
            "qdrant_latency_ms": args.qdrant_latency_ms,
            "broker_poll_ms": args.broker_poll_ms,
            "repeats": args.repeats,
        },
        "workloads": results,
    }
    args.output_dir.mkdir(parents=True, exist_ok=True)
    output = args.output_dir / f"ingest-e2e-{args.label}.json"
    output.write_text(json.dumps(payload, indent=2) + "\n")
    print(render_table([payload]))
    print(f"wrote {output}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
