"""Row upcasters: bring rows written at an older schema revision up to the target (R17-06).

Every Alembic migration newer than ``BASELINE_REVISION`` that alters an exported table must
register here, next to the schema change, either

- ``@upcaster(revision, table)`` on a function that maps one JSON-encoded row (the dict as it
  is stored in the archive) from the schema BEFORE that revision to the schema AFTER it, or
- ``no_change(revision, table, note)`` when the change needs no row rewrite (for example a new
  nullable column: the importer fills a missing column with the model default).

``tests/test_portability_upcasters.py`` scans the migrations and fails CI for a revision that
touches an exported table and is in neither form. A table file records the revision it was
written at; ``steps_for`` returns the upcasters of every later revision up to the target head,
in migration order. Upcasters work on the encoded row and must be pure and deterministic.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Final

BASELINE_REVISION: Final[str] = "20261215_0001"

EncodedRow = dict[str, Any]
RowFn = Callable[[EncodedRow], EncodedRow]


@dataclass(frozen=True, slots=True)
class Upcaster:
    """``fn`` is None for a "no change needed" marker (``note`` says why)."""

    fn: RowFn | None
    note: str = ""


# revision -> table -> upcaster
UPCASTERS: dict[str, dict[str, Upcaster]] = {}


def upcaster(revision: str, table: str, note: str = "") -> Callable[[RowFn], RowFn]:
    """Register a row upcaster for ``table`` at ``revision``."""

    def register(fn: RowFn) -> RowFn:
        _add(revision, table, Upcaster(fn, note))
        return fn

    return register


def no_change(revision: str, table: str, note: str) -> None:
    """Mark that the migration ``revision`` changed ``table`` without needing a row rewrite."""
    if not note.strip():
        raise ValueError("a no-change marker needs a note")
    _add(revision, table, Upcaster(None, note))


def _add(revision: str, table: str, entry: Upcaster) -> None:
    tables = UPCASTERS.setdefault(revision, {})
    if table in tables:
        raise ValueError("duplicate upcaster registration")
    tables[table] = entry


def steps_for(
    table: str,
    written: str,
    chain: Sequence[str],
    registry: dict[str, dict[str, Upcaster]] | None = None,
) -> list[RowFn]:
    """Row functions to apply to rows of ``table`` written at revision ``written``.

    ``chain`` lists the target's revisions from the oldest to the head. Raises ``ValueError``
    when ``written`` is not in the chain (the caller reports an unknown revision).
    """
    source = UPCASTERS if registry is None else registry
    position = list(chain).index(written)
    steps: list[RowFn] = []
    for revision in chain[position + 1 :]:
        entry = source.get(revision, {}).get(table)
        if entry is not None and entry.fn is not None:
            steps.append(entry.fn)
    return steps


def upcast_row(row: EncodedRow, steps: Sequence[RowFn]) -> EncodedRow:
    for step in steps:
        row = step(dict(row))
    return row


# Registrations, oldest revision first.
no_change(
    "20261224_0001",
    "org_model_provider_settings",
    "new nullable column token_profile; older rows import as NULL (the deployment's profile)",
)


# --- 1.8.0 (R18-01): evaluation run data model --------------------------------------------
# Archives written before this revision lack every new column. They are all nullable or
# have a constant default, so the importer fills them with the model default; the tenant
# column is set to the target organization (RuleKind.TARGET_ORG) and an old run reads as an
# empty fingerprint with no dataset version. No row rewrite is needed.
_RUN_MODEL_REVISION = "20261216_0001"
no_change(
    _RUN_MODEL_REVISION,
    "evaluation_runs",
    "new columns are nullable or defaulted; old runs have an empty fingerprint",
)
no_change(
    _RUN_MODEL_REVISION,
    "evaluation_results",
    "new columns are nullable or defaulted; old results have no run item",
)
no_change(
    _RUN_MODEL_REVISION,
    "evaluation_run_items",
    "new table; archives written earlier contain no rows for it",
)
no_change(
    "20261216_0002",
    "evaluation_results",
    "backfills organization_id, adds the index and the unique constraint; no column changes",
)
no_change(
    "20261216_0002",
    "evaluation_runs",
    "backfills organization_id from the dataset; no column changes",
)


# --- 1.8.0 (R18-04): evaluation question rules -----------------------------------------------
# Archives written before this revision have no rule columns on questions: they are nullable and
# read as the legacy behavior. An old version snapshot holds no questions (snapshot format 1),
# which a run reads as "use the live questions".
no_change(
    "20261216_0003",
    "evaluation_questions",
    "new columns are nullable; a NULL field reads as the legacy behavior",
)


# --- 1.8.0 (R18-06): judge tables ------------------------------------------------------------
# New tables only; archives written earlier contain no rows for them.
for _table in ("evaluation_calibration_examples", "evaluation_item_reviews"):
    no_change("20261216_0004", _table, "new table; earlier archives have no rows for it")

# --- 1.8.0 (R18-07): reference runs ----------------------------------------------------------
no_change(
    "20261216_0005",
    "evaluation_reference_runs",
    "new table; earlier archives have no rows for it",
)


# 1.9.0 (R19-03) creates the table and seeds the built-in rows; no archived row is older.
no_change("20261220_0003", "ai_security_policies", "table created and seeded")
no_change("20261220_0006", "ai_security_policies", "built-in restricted_topic policy seeded")
no_change("20261220_0006", "documents", "two columns added, both with a default")
no_change("20261220_0007", "documents", "one index added")
no_change("20261220_0008", "ai_security_policies", "built-in sensitive_output policy seeded")
no_change("20261220_0008", "chat_shares", "one nullable column added")
no_change("20261220_0008", "webhooks", "four nullable columns added, dropped on export")
no_change("20261220_0009", "ai_security_issues", "one column with a default and an index added")
no_change("20261220_0009", "org_ai_security_settings", "one column with a default added")

# Connector expansion (C0a, C0c): wider item types and who can see an item in its source.
for _table in ("external_items", "external_item_tombstones"):
    no_change("20261227_0001", _table, "item_type allows two more values; no column changes")
no_change(
    "20261227_0002",
    "connector_connections",
    "one column added; archived connections read as record_only, the default",
)
no_change("20261227_0003", "external_items", "one nullable column and one with a default added")
no_change("20261227_0003", "connector_sync_jobs", "one nullable column added")
no_change("20261227_0004", "external_items", "one index added")
no_change("20261228_0001", "document_chunks", "one nullable column added")
no_change("20261228_0002", "document_references", "one nullable column added")
no_change("20261228_0003", "document_versions", "one index added")
for _table in ("notifications", "email_delivery_logs", "user_notification_preferences"):
    no_change("20261228_0005", _table, "event_type allows more values; no column changes")
no_change("20261228_0004", "automations", "new table; earlier archives have no rows for it")
# Sync reliability: an archived run has no progress details, and its counts are 0.
no_change("20261228_0006", "connector_sync_runs", "columns added, nullable or with a default")
no_change("20261228_0006", "connector_sync_jobs", "one nullable column added")
no_change("20261228_0007", "org_model_provider_change_log", "one nullable column added")
no_change("20261228_0008", "org_model_provider_change_log", "one index added")
for _table in ("email_delivery_logs", "user_notification_preferences"):
    no_change("20261228_0010", _table, "event_type allows more values; user_id may be empty")
