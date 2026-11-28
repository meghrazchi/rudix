#!/usr/bin/env python3
"""Failure-injection schedule for a load or soak run (R10-03). Standard library only.

Builds a schedule of six actions at offsets into a run and writes a JSON log of what was
planned and what was executed:

``kill_api_replica``        kill one API replica (it must be replaced or restarted)
``kill_worker``             kill one Celery worker
``restart_redis``           restart Redis
``failover_postgres``       fail PostgreSQL over (Compose has no standby: a restart)
``lose_qdrant_node``        stop one Qdrant node, start it again after the recovery delay
``drop_broker_connection``  pause the broker, resume it after the recovery delay

By default it only prints the commands for ``--target compose`` or ``--target kubernetes``
and writes the log with every action ``planned``; nothing is executed. ``--execute`` runs
the schedule in real time, and only together with an explicit ``--project`` (Compose) or
``--namespace`` (Kubernetes). PostgreSQL, Redis, Qdrant and the broker are usually managed
services outside the chart: on Kubernetes those actions are ``manual`` unless
``--command ACTION=...`` supplies the command (and ``--recover ACTION=...`` its recovery).

    python3 ci/load/failure_injection.py --target compose --duration-seconds 86400 \\
        --log ci/load/results/soak_failures.json
    python3 ci/load/failure_injection.py --target kubernetes --namespace rudix-staging \\
        --duration-seconds 86400 --execute --log ci/load/results/soak_failures.json

Exit codes: 0 done, 1 an executed command failed, 2 usage.
"""

from __future__ import annotations

import argparse
import json
import shlex
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ACTIONS: tuple[str, ...] = (
    "kill_api_replica",
    "kill_worker",
    "restart_redis",
    "failover_postgres",
    "lose_qdrant_node",
    "drop_broker_connection",
)
TARGETS = ("compose", "kubernetes")
DEFAULT_RECOVERY_SECONDS = 300.0
FIRST_POD = "{first_pod}"
Commands = list[list[str]]


@dataclass
class Step:
    """One action at an offset; ``commands`` run in order, ``recovery`` after the delay."""

    action: str
    offset_seconds: float
    commands: list[list[str]] = field(default_factory=list)
    recovery: list[list[str]] = field(default_factory=list)
    recovery_offset_seconds: float | None = None
    status: str = "planned"
    executed_at: str | None = None
    returncodes: list[int] = field(default_factory=list)
    note: str = ""


def default_offsets(duration: float, actions: Sequence[str] = ACTIONS) -> dict[str, float]:
    """Evenly spaced offsets: action ``i`` of ``n`` at ``duration * (i + 1) / (n + 1)``."""
    count = len(actions)
    return {name: round(duration * (i + 1) / (count + 1), 3) for i, name in enumerate(actions)}


def parse_assignments(values: Sequence[str], *, what: str) -> dict[str, str]:
    """``ACTION=value`` pairs; unknown action names raise ``ValueError``."""
    parsed: dict[str, str] = {}
    for raw in values:
        name, sep, value = raw.partition("=")
        if not sep or name.strip() not in ACTIONS or not value.strip():
            raise ValueError(f"invalid {what} entry: {raw!r}")
        parsed[name.strip()] = value.strip()
    return parsed


def _kubectl(namespace: str, *args: str) -> list[str]:
    return ["kubectl", "-n", namespace, *args]


def compose_commands(
    project: str, *, api: str, worker: str
) -> dict[str, tuple[Commands, Commands]]:
    compose = ["docker", "compose", "-p", project]
    return {
        "kill_api_replica": ([["docker", "kill", f"{project}-{api}-1"]], []),
        "kill_worker": ([["docker", "kill", f"{project}-{worker}-1"]], []),
        "restart_redis": ([[*compose, "restart", "redis"]], []),
        "failover_postgres": ([[*compose, "restart", "postgres"]], []),
        "lose_qdrant_node": ([[*compose, "stop", "qdrant"]], [[*compose, "start", "qdrant"]]),
        "drop_broker_connection": (
            [[*compose, "pause", "rabbitmq"]],
            [[*compose, "unpause", "rabbitmq"]],
        ),
    }


def kubernetes_commands(
    namespace: str, *, api: str, worker: str
) -> dict[str, tuple[Commands, Commands]]:
    def _kill_one(component: str) -> Commands:
        selector = f"app.kubernetes.io/component={component}"
        return [
            _kubectl(namespace, "get", "pods", "-l", selector, "-o", "name"),
            _kubectl(namespace, "delete", FIRST_POD, "--wait=false"),
        ]

    return {"kill_api_replica": (_kill_one(api), []), "kill_worker": (_kill_one(worker), [])}


def build_schedule(
    *,
    target: str,
    duration: float,
    scope: str,
    offsets: dict[str, float] | None = None,
    overrides: dict[str, str] | None = None,
    recoveries: dict[str, str] | None = None,
    recovery_seconds: float = DEFAULT_RECOVERY_SECONDS,
    api: str = "api",
    worker: str | None = None,
) -> list[Step]:
    """The steps in offset order. ``scope`` is the Compose project or Kubernetes namespace."""
    if target not in TARGETS:
        raise ValueError(f"unknown target {target!r}")
    when = {**default_offsets(duration), **(offsets or {})}
    if target == "compose":
        known = compose_commands(scope, api=api, worker=worker or "worker")
    else:
        known = kubernetes_commands(scope, api=api, worker=worker or "worker-ingest")
    steps: list[Step] = []
    for action in ACTIONS:
        empty: tuple[Commands, Commands] = ([], [])
        commands, recovery = known.get(action, empty)
        if overrides and action in overrides:
            commands = [shlex.split(overrides[action])]
        if recoveries and action in recoveries:
            recovery = [shlex.split(recoveries[action])]
        step = Step(action=action, offset_seconds=when[action], commands=commands)
        if recovery:
            step.recovery = recovery
            step.recovery_offset_seconds = when[action] + recovery_seconds
        if not commands:
            step.status = "manual"
            step.note = "managed service: run the provider's failover or restart by hand"
        steps.append(step)
    return sorted(steps, key=lambda s: s.offset_seconds)


def render(steps: Sequence[Step]) -> str:
    lines = []
    for step in steps:
        lines.append(f"# {step.action} at +{step.offset_seconds:g}s ({step.status})")
        if step.note:
            lines.append(f"#   {step.note}")
        lines.extend("  " + shlex.join(command) for command in step.commands)
        if step.recovery:
            lines.append(f"# recovery at +{step.recovery_offset_seconds:g}s")
            lines.extend("  " + shlex.join(command) for command in step.recovery)
    return "\n".join(lines) + "\n"


def write_log(path: str, header: dict[str, Any], steps: Sequence[Step]) -> None:
    payload = {**header, "actions": [asdict(step) for step in steps]}
    Path(path).write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


Runner = Callable[[list[str]], "subprocess.CompletedProcess[str]"]


def _run(command: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, capture_output=True, text=True, timeout=120, check=False)


def run_commands(commands: Sequence[list[str]], runner: Runner) -> list[int]:
    """Run in order; ``{first_pod}`` is the first line the previous command printed."""
    codes: list[int] = []
    previous = ""
    for command in commands:
        first = previous.splitlines()[0].strip() if previous.strip() else ""
        if any(FIRST_POD in part for part in command) and not first:
            codes.append(1)
            break
        argv = [part.replace(FIRST_POD, first) for part in command]
        result = runner(argv)
        codes.append(int(result.returncode))
        previous = result.stdout or ""
        if result.returncode != 0:
            break
    return codes


def execute(
    steps: list[Step],
    *,
    log: Callable[[], None],
    runner: Runner = _run,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> bool:
    """Run every step at its offset (and its recovery later); False when a command failed."""
    started = clock()
    events: list[tuple[float, Step, bool]] = []
    for step in steps:
        if step.commands:
            events.append((step.offset_seconds, step, False))
        if step.recovery and step.recovery_offset_seconds is not None:
            events.append((step.recovery_offset_seconds, step, True))
    ok = True
    for offset, step, is_recovery in sorted(events, key=lambda e: e[0]):
        wait = started + offset - clock()
        if wait > 0:
            sleep(wait)
        codes = run_commands(step.recovery if is_recovery else step.commands, runner)
        step.returncodes.extend(codes)
        failed = any(code != 0 for code in codes)
        ok = ok and not failed
        if not is_recovery:
            step.executed_at = datetime.now(UTC).isoformat()
            step.status = "failed" if failed else "executed"
        elif failed:
            step.status = "recovery_failed"
        log()
    return ok


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--target", choices=TARGETS, required=True)
    parser.add_argument("--duration-seconds", type=float, required=True)
    parser.add_argument("--project", default=None, help="Compose project (required to execute)")
    parser.add_argument("--namespace", default=None, help="Kubernetes namespace (to execute)")
    parser.add_argument("--offset", action="append", default=[], help="ACTION=SECONDS")
    parser.add_argument("--command", action="append", default=[], help="ACTION='argv ...'")
    parser.add_argument("--recover", action="append", default=[], help="ACTION='argv ...'")
    parser.add_argument("--recovery-seconds", type=float, default=DEFAULT_RECOVERY_SECONDS)
    parser.add_argument("--api-name", default="api", help="API service or component name")
    parser.add_argument("--worker-name", default=None, help="worker service or component name")
    parser.add_argument("--log", required=True, help="JSON log of planned and executed actions")
    parser.add_argument("--execute", action="store_true", help="run the schedule for real")
    args = parser.parse_args(argv)
    if args.duration_seconds <= 0 or args.recovery_seconds < 0:
        parser.error("--duration-seconds must be > 0 and --recovery-seconds >= 0")
    scope = args.project if args.target == "compose" else args.namespace
    if args.execute and not scope:
        flag = "--project" if args.target == "compose" else "--namespace"
        parser.error(f"--execute needs an explicit {flag}")
    try:
        args.offsets = {
            k: float(v) for k, v in parse_assignments(args.offset, what="offset").items()
        }
        args.overrides = parse_assignments(args.command, what="command")
        args.recoveries = parse_assignments(args.recover, what="recover")
    except ValueError as exc:
        parser.error(str(exc))
    if any(not 0 <= value <= args.duration_seconds for value in args.offsets.values()):
        parser.error("offsets must lie within the run")
    args.scope = scope or ("rudix" if args.target == "compose" else "<namespace>")
    return args


def main(
    argv: Sequence[str] | None = None,
    *,
    runner: Runner = _run,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    args = _parse_args(argv)
    steps = build_schedule(
        target=args.target,
        duration=args.duration_seconds,
        scope=args.scope,
        offsets=args.offsets,
        overrides=args.overrides,
        recoveries=args.recoveries,
        recovery_seconds=args.recovery_seconds,
        api=args.api_name,
        worker=args.worker_name,
    )
    header = {
        "target": args.target,
        "scope": args.scope,
        "duration_seconds": args.duration_seconds,
        "mode": "execute" if args.execute else "plan",
        "started_at": datetime.now(UTC).isoformat(),
    }
    write_log(args.log, header, steps)
    sys.stdout.write(render(steps))
    if not args.execute:
        sys.stdout.write("PLAN ONLY: nothing executed (add --execute with an explicit scope)\n")
        return 0
    ok = execute(steps, log=lambda: write_log(args.log, header, steps), runner=runner, sleep=sleep)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
