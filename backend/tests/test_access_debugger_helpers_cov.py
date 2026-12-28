"""Pure helper coverage for the access debugger adapter (trace parsing, remediation)."""

import os
from types import SimpleNamespace

import pytest

os.environ.setdefault("ENVIRONMENT", "test")
os.environ.setdefault("API_BASE_URL", "http://localhost:8000")
os.environ.setdefault("FRONTEND_BASE_URL", "http://localhost:3000")
os.environ.setdefault(
    "DATABASE_URL", "postgresql+asyncpg://postgres:postgres@localhost:5432/rag_app"
)
os.environ.setdefault("QDRANT_URL", "http://localhost:6333")
os.environ.setdefault("QDRANT_COLLECTION", "documents")
os.environ.setdefault("OBJECT_STORAGE_ENDPOINT", "http://localhost:9000")
os.environ.setdefault("OBJECT_STORAGE_ACCESS_KEY", "storageadmin")
os.environ.setdefault("OBJECT_STORAGE_SECRET_KEY", "storageadmin")
os.environ.setdefault("OBJECT_STORAGE_BUCKET", "documents")
os.environ.setdefault("RABBITMQ_URL", "amqp://admin:admin123@localhost:5672//")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")
os.environ.setdefault("OPENAI_API_KEY", "sk-test")
os.environ.setdefault("AUTH_PROVIDER", "app")
os.environ.setdefault("APP_AUTH_SECRET", "test-secret")

from app.auth.policy_engine import DenyReason, PermissionResult
from app.interfaces.http import admin_access_debugger as dbg


def test_parse_trace_classifies_each_entry_shape() -> None:
    steps = dbg._parse_trace(
        [
            "tenant_boundary",
            "owner_admin_override:allow",
            "explicit_resource_deny:deny(explicit_resource_deny)",
            "collection_allow:pass",
            "feature_entitlement:pass(flag off)",
            "role_permission:skipped",
            "connector_acl:",
        ]
    )
    shape = [(s.rule, s.outcome, s.detail) for s in steps]
    assert shape == [
        ("tenant_boundary", "pass", None),
        ("owner_admin_override", "allow", None),
        ("explicit_resource_deny", "deny", "explicit_resource_deny"),
        ("collection_allow", "pass", None),
        ("feature_entitlement", "pass", "flag off"),
        ("role_permission", "pass", "skipped"),
        ("connector_acl", "pass", None),
    ]


def test_build_reason_chain_maps_rules_to_layers_and_skips_unknown_entries() -> None:
    chain = dbg._build_reason_chain(
        [
            "tenant_boundary:pass",
            "explicit_resource_allow:allow",
            "connector_acl:deny(connector_acl_denied)",
            "custom_rule:pass(why)",
            "garbage-without-outcome",
        ]
    )
    assert [(c.layer, c.outcome, c.detail) for c in chain] == [
        ("organization_membership", "pass", None),
        ("document_acl", "allow", None),
        ("connector_acl", "deny", "connector_acl_denied"),
        ("custom_rule", "pass", "why"),
    ]


@pytest.mark.parametrize(
    ("reason", "needle"),
    [
        (DenyReason.insufficient_role, "role with sufficient permissions"),
        (DenyReason.explicit_resource_deny, "explicit deny overrides"),
        (DenyReason.connector_acl_denied, "connector ACL"),
        (DenyReason.feature_not_entitled, "feature flags"),
        (DenyReason.collection_not_accessible, "collection the user cannot access"),
        (DenyReason.no_organization_context, "member of an organisation"),
        (DenyReason.tenant_boundary, "cross-tenant access is blocked"),
        (DenyReason.system_deny, "Review the user's role"),
        (None, "Review the user's role"),
    ],
)
def test_remediation_suggests_a_fix_for_each_deny_reason(
    reason: DenyReason | None, needle: str
) -> None:
    suggestions = dbg._remediation_from_decision("deny", "rule", reason, "document")
    assert suggestions
    assert any(needle in s for s in suggestions)


def test_remediation_is_empty_for_allowed_decisions() -> None:
    assert dbg._remediation_from_decision("allow", "role_permission", None, "document") == []


def _result(result: PermissionResult, rule: str, reason: DenyReason | None) -> SimpleNamespace:
    return SimpleNamespace(result=result, matched_rule=rule, deny_reason=reason)


@pytest.mark.parametrize(
    ("result", "expected"),
    [
        (_result(PermissionResult.allow, "role_permission", None), "allowed"),
        (_result(PermissionResult.allow, "collection_allow", None), "inherited"),
        (
            _result(PermissionResult.deny, "connector_acl", DenyReason.connector_acl_denied),
            "restricted",
        ),
        (
            _result(PermissionResult.deny, "feature_entitlement", DenyReason.feature_not_entitled),
            "unavailable",
        ),
        (
            _result(PermissionResult.deny, "x", DenyReason.unknown_resource_type),
            "unavailable",
        ),
        (_result(PermissionResult.deny, "x", DenyReason.no_organization_context), "denied"),
        (_result(PermissionResult.deny, "x", DenyReason.tenant_boundary), "denied"),
        (_result(PermissionResult.deny, "x", DenyReason.insufficient_role), "denied"),
    ],
)
def test_extended_status(result: SimpleNamespace, expected: str) -> None:
    assert dbg._extended_status(result) == expected  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("resource_type", "href"),
    [
        ("document", "/documents/abc"),
        ("collection", "/collections/abc"),
        ("connector", "/connectors/abc"),
        ("connector_source_item", "/connectors/abc"),
        ("graph_entity", "/graph/entities/abc"),
        ("graph_evidence", "/graph/entities/abc"),
    ],
)
def test_troubleshooting_links_include_resource_specific_link(
    resource_type: str, href: str
) -> None:
    links = dbg._troubleshooting_links(resource_type, "abc")
    assert [link.href for link in links[:2]] == ["/admin/audit-logs", "/admin/permissions"]
    assert links[-1].href == href


def test_troubleshooting_links_without_resource_id_are_generic() -> None:
    links = dbg._troubleshooting_links("document", None)
    assert [link.href for link in links] == ["/admin/audit-logs", "/admin/permissions"]
    assert len(dbg._troubleshooting_links("unknown_kind", "abc")) == 2
