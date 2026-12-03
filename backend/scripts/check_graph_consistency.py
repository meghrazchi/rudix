"""Report Neo4j graph consistency: duplicate keys, orphans, cross-organization edges (R14-01).

Neo4j Community has no node-key constraints, so uniqueness is enforced by MERGE (D9); this
check finds what slipped through. It prints the report as JSON (counts only).

Usage::

    python -m scripts.check_graph_consistency [--organization-id <uuid>]

Exit codes: 0 when consistent or the enterprise graph is disabled, 1 when the report finds
a problem, 2 when the check could not run (driver unavailable or a query failed).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from uuid import UUID

from app.clients.neo4j_client import close_neo4j, init_neo4j
from app.core.config import settings
from app.core.logging import get_logger
from app.domains.graph.repositories.consistency_repository import check_graph_consistency

logger = get_logger("scripts.check_graph_consistency")

EXIT_CONSISTENT = 0
EXIT_INCONSISTENT = 1
EXIT_NOT_CHECKED = 2


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument(
        "--organization-id",
        type=UUID,
        default=None,
        help="Check one organization (default: every organization).",
    )
    return parser.parse_args(argv)


async def run(organization_id: UUID | None = None) -> int:
    if not settings.enterprise_graph_enabled:
        logger.info("graph.consistency.script_skipped", reason="enterprise_graph_disabled")
        return EXIT_CONSISTENT
    try:
        await init_neo4j()
        report = await check_graph_consistency(organization_id)
    finally:
        await close_neo4j()
    print(json.dumps(report.model_dump(), indent=2, sort_keys=True))
    if not report.checked:
        return EXIT_NOT_CHECKED
    return EXIT_CONSISTENT if report.consistent else EXIT_INCONSISTENT


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    return asyncio.run(run(args.organization_id))


if __name__ == "__main__":
    sys.exit(main())
