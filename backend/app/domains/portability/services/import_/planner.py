"""Assemble the import plan and the check summary from the walk and the database checks."""

from __future__ import annotations

from collections.abc import Mapping

from app.domains.portability.registry import RuleKind, get_entry
from app.domains.portability.services.import_.rows import TableNormalizer
from app.domains.portability.services.import_.schemas import (
    CheckResult,
    Issue,
    SkippedRows,
    TablePlan,
)

_REISSUED = (RuleKind.REISSUE, RuleKind.REDACT)

CHECK_CODES: dict[str, frozenset[str]] = {
    "format_version": frozenset({"format_newer_minor"}),
    "schema_revision": frozenset(
        {
            "archive_newer_than_target",
            "unknown_table_revision",
            "unknown_columns_skipped",
            "missing_required_column",
        }
    ),
    "registry_coverage": frozenset({"unknown_table", "unexpected_table"}),
    "row_values": frozenset({"invalid_row_value"}),
    "foreign_keys": frozenset({"dangling_reference", "unmapped_user_references"}),
    "instance_references": frozenset(
        {"connector_provider_missing", "unknown_permission", "unknown_flag"}
    ),
    "organization_conflicts": frozenset({"slug_conflict", "domain_conflict"}),
    "malware_scan": frozenset({"malware_detected", "malware_scan_failed", "malware_scan_bypassed"}),
    "quota": frozenset({"quota_exceeded"}),
}


def table_plans(
    counts: Mapping[str, int],
    normalizers: Mapping[str, TableNormalizer],
    skipped: list[SkippedRows],
    *,
    users_to_create: int,
) -> list[TablePlan]:
    skipped_by_table = {s.table: s.count for s in skipped}
    plans = []
    for name in sorted(normalizers):
        if counts.get(name, 0) == 0:
            continue  # empty tables stay out of the plan to keep it compact
        norm, entry = normalizers[name], get_entry(name)
        rows = counts.get(name, 0)
        omitted = rows - users_to_create if name == "users" else skipped_by_table.get(name, 0)
        plans.append(
            TablePlan(
                table=name,
                rows_in_archive=rows,
                to_create=max(rows - omitted, 0),
                skipped=omitted,
                reissued_columns=sorted(
                    c for c, rule in entry.columns.items() if rule.kind in _REISSUED
                ),
                status_override=dict(entry.status_override),
                skipped_columns=sorted(norm.unknown_columns),
                defaulted_columns=sorted(norm.missing_columns),
                upcast_from=norm.written_revision if norm.upcast else None,
            )
        )
    return plans


def check_results(issues: list[Issue], *, scan_enabled: bool) -> list[CheckResult]:
    results = [CheckResult(name="archive_integrity", status="passed")]
    for name, codes in CHECK_CODES.items():
        hits = [i for i in issues if i.code in codes]
        if name == "malware_scan" and not scan_enabled:
            status = "skipped"
        elif any(i.severity == "error" for i in hits):
            status = "failed"
        elif any(i.severity == "warning" for i in hits):
            status = "warning"
        else:
            status = "passed"
        results.append(CheckResult(name=name, status=status))  # type: ignore[arg-type]
    return results
