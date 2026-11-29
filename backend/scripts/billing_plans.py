#!/usr/bin/env python3
"""Manage the billing plan catalogue (``billing_plans``, 0.9.0, R09-03).

    import --file plans.json   validate every plan, then upsert them by plan_key in one
                               transaction (plans missing from the file are left as they are;
                               set "is_active": false to retire one)
    export --file plans.json   write every plan, active or not, in the import format
    list                       print plan keys, status, and configured provider intervals

The file is ``{"plans": [...]}`` (see ``scripts/billing_plans.example.json``).
``quota_limits`` keys must be quota types, ``stage_limits`` a map of stage name to bool,
``provider_prices`` ``{"stripe": {"month": "price_...", "year": "price_..."}}``, and
``display_prices`` ``{"month": {"amount_minor": 2900, "currency": "usd"}}``. Price ids are
not secrets; never put keys in this file. Exit status 2 on a validation error.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any, TextIO

from pydantic import ValidationError

from app.db.session import SessionLocal
from app.domains.billing.repositories.billing import BillingRepository
from app.domains.billing.services import plan_catalog
from app.domains.billing.services.plan_catalog import PlanDefinition

COMMANDS = ("import", "export", "list")
_repo = BillingRepository()


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("command", choices=COMMANDS)
    parser.add_argument("--file", type=Path, default=None, help="plans JSON (import, export)")
    args = parser.parse_args(argv)
    if args.command in ("import", "export") and args.file is None:
        parser.error(f"{args.command} needs --file")
    return args


def _print(out: TextIO, payload: Any) -> None:
    print(json.dumps(payload, default=str, sort_keys=True), file=out, flush=True)


def load_definitions(path: Path) -> list[PlanDefinition]:
    """Parse and validate the whole file; raises ``ValueError`` with a safe message."""
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"cannot read {path.name}: {type(exc).__name__}") from None
    plans = document.get("plans") if isinstance(document, dict) else None
    if not isinstance(plans, list):
        raise ValueError('the file must be an object with a "plans" list')
    definitions: list[PlanDefinition] = []
    for index, raw in enumerate(plans):
        try:
            definitions.append(PlanDefinition.model_validate(raw))
        except ValidationError as exc:
            first = exc.errors()[0]
            where = ".".join(str(part) for part in first.get("loc", ()))
            raise ValueError(f"plans[{index}].{where}: {first.get('msg')}") from None
    keys = [definition.plan_key for definition in definitions]
    duplicates = sorted({key for key in keys if keys.count(key) > 1})
    if duplicates:
        raise ValueError(f"duplicate plan_key: {', '.join(duplicates)}")
    return definitions


def _row_to_definition(row: Any) -> dict[str, Any]:
    return PlanDefinition(
        plan_key=row.plan_key,
        display_name=row.display_name,
        is_active=bool(row.is_active),
        sort_order=int(row.sort_order or 0),
        quota_limits=dict(row.quota_limits or {}),
        stage_limits=row.stage_limits,
        provider_prices=dict(row.provider_prices or {}),
        display_prices=dict(row.display_prices or {}),
    ).to_row()


async def run(
    argv: Sequence[str] | None = None,
    out: TextIO = sys.stdout,
    session_factory: Any = SessionLocal,
) -> int:
    args = _parse_args(argv)
    if args.command == "import":
        try:
            definitions = load_definitions(args.file)
        except ValueError as exc:
            _print(out, {"error": "invalid_plans", "message": str(exc)})
            return 2
        async with session_factory() as session:
            for definition in definitions:
                await _repo.upsert_plan(session, definition.to_row())
            await session.commit()
        plan_catalog.invalidate_cache()
        _print(out, {"imported": [definition.plan_key for definition in definitions]})
        return 0
    async with session_factory() as session:
        rows = await _repo.list_plans(session, active_only=False)
    if args.command == "export":
        document = {"plans": [_row_to_definition(row) for row in rows]}
        args.file.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", "utf-8")
        _print(out, {"exported": len(rows), "file": str(args.file)})
        return 0
    _print(
        out,
        {
            "plans": [
                {
                    "plan_key": row.plan_key,
                    "display_name": row.display_name,
                    "is_active": bool(row.is_active),
                    "providers": {
                        provider: sorted(prices)
                        for provider, prices in (row.provider_prices or {}).items()
                    },
                }
                for row in rows
            ]
        },
    )
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    return asyncio.run(run(argv))


if __name__ == "__main__":
    raise SystemExit(main())
