"""Render ``docs/api/PORTABILITY_COVERAGE.md`` from the portability registry (R17-01)."""

from __future__ import annotations

from collections import Counter

from app.domains.portability.registry.catalog import iter_entries
from app.domains.portability.registry.model import ColumnRule, Policy, RuleKind, TableEntry

REGENERATE_HINT = "cd backend && .venv/bin/python scripts/generate_portability_coverage.py"


def _parent_path(entry: TableEntry) -> str:
    if not entry.parent:
        return "-"
    hops = [f"`{hop.fk_column}` -> `{hop.parent_table}`" for hop in entry.parent]
    return "; ".join(hops)


def _describe(column: str, rule: ColumnRule) -> str:
    text = f"`{column}`: {rule.kind.value}"
    if rule.kind is RuleKind.JSON_REFS:
        refs = ", ".join(f"`{ref.path}` -> `{ref.target_table}`" for ref in rule.json_refs)
        text += f" ({refs})"
    return text


def _column_rules(entry: TableEntry) -> str:
    users = sorted(c for c, r in entry.columns.items() if r.kind is RuleKind.REMAP_USER)
    others = [
        _describe(c, r)
        for c, r in sorted(entry.columns.items())
        if r.kind is not RuleKind.REMAP_USER
    ]
    parts = list(others)
    if users:
        parts.append("remap_user: " + ", ".join(f"`{c}`" for c in users))
    if entry.via is not None:
        parts.append(f"via: `{entry.via.table}.{entry.via.column}` (members only)")
    if entry.status_override:
        values = ", ".join(f"`{c}`={v!r}" for c, v in sorted(entry.status_override.items()))
        parts.append(f"set after import: {values}")
    return "<br>".join(parts) if parts else "-"


def render_coverage() -> str:
    entries = list(iter_entries())
    scopes = Counter(e.scope.value for e in entries)
    policies = Counter(e.policy.value for e in entries)
    lines = [
        "# Portability coverage",
        "",
        "<!-- Generated from backend/app/domains/portability/registry. Do not edit by hand. -->",
        f"<!-- Regenerate: {REGENERATE_HINT} -->",
        "",
        "How every database table travels in an organization archive (v1.7.0). Columns that are",
        "not listed under column rules are exported as they are. `remap_user` columns are",
        "translated through the identity map on import. `via` limits an identity table to rows",
        "referenced by the exported organization's members. `set after import` values are forced",
        "on every imported row whose secret was redacted or reissued. Secret columns are",
        "dropped, redacted, or reissued; secrets are never exported.",
        "",
        f"Tables: {len(entries)}. By scope: "
        + ", ".join(f"{k} {scopes[k]}" for k in sorted(scopes))
        + ". By policy: "
        + ", ".join(f"{k} {policies[k]}" for k in sorted(policies))
        + ".",
        "",
        "| Table | Scope | Policy | Parent path | Column rules |",
        "|---|---|---|---|---|",
    ]
    for entry in entries:
        lines.append(
            f"| `{entry.table}` | {entry.scope.value} | {entry.policy.value} | "
            f"{_parent_path(entry)} | {_column_rules(entry)} |"
        )
    lines.append("")
    lines.append(f"Exported tables: {sum(1 for e in entries if e.policy is Policy.EXPORT)}.")
    lines.append("")
    return "\n".join(lines)
