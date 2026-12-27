"""Reads what the org says about its objects, permissions, groups, and people."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime
from itertools import batched
from typing import Any

from app.core.logging import get_logger
from app.domains.connectors.providers.salesforce.access import (
    SHARE_TABLES,
    AccessSnapshot,
    Directory,
)
from app.domains.connectors.providers.salesforce.client import SalesforceClient
from app.domains.connectors.providers.salesforce.config import OBJECT_CHOICES, SalesforceConfig
from app.domains.connectors.providers.salesforce.plan import (
    ARTICLE_SUFFIX,
    ObjectPlan,
    build_plan,
    candidate_fields,
    id_list,
    name_list,
    object_kind,
)
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
)

_logger = get_logger("connectors.salesforce")
_IDS_PER_QUERY = 200
_FIELDS_PER_QUERY = 100
_MAX_GROUP_DEPTH = 20


async def resolve_objects(client: SalesforceClient, config: SalesforceConfig) -> list[str]:
    """API names in sync order, without the ones this sign-in cannot read."""
    available = await client.object_names()
    names: list[str] = []
    for choice in config.objects:
        if choice == "knowledge":
            # Article objects are named by the customer.
            names += sorted(name for name in available if name.endswith(ARTICLE_SUFFIX))
        elif OBJECT_CHOICES[choice] in available:
            names.append(OBJECT_CHOICES[choice])
    if not names:
        raise ConnectorContentError("The Salesforce user cannot read any of the chosen content")
    return names


async def load_plans(
    client: SalesforceClient, config: SalesforceConfig, names: Iterable[str]
) -> tuple[dict[str, ObjectPlan], AccessSnapshot]:
    descriptions: dict[str, dict[str, Any]] = {}
    lists_deleted: dict[str, bool] = {}
    for name in names:
        description = await client.describe(name)
        descriptions[name] = {**description, "name": name}
        # Always asked for records: a refusal must fail the sync, not hide deletions.
        lists_deleted[name] = True
        if name.endswith(ARTICLE_SUFFIX):
            parent = await client.describe(name.removesuffix("v"))
            lists_deleted[name] = parent.get("replicateable") is True
    candidates = {
        name: candidate_fields(description, config.extra_fields)
        for name, description in descriptions.items()
    }
    snapshot = await _load_snapshot(client, candidates)
    plans: dict[str, ObjectPlan] = {}
    for name, description in descriptions.items():
        if not snapshot.readers(name):
            # Not even the integration user is listed: the permission tables are not readable.
            raise ConnectorPermissionError("Salesforce does not show who may read an object")
        plan = build_plan(
            description, candidates[name], snapshot, lists_deleted=lists_deleted[name]
        )
        plans[name] = plan
        found = {field.name for field in plan.fields}
        missing = set(config.extra_fields.get(object_kind(name), ())) - found
        if missing or len(found) < len(candidates[name]):
            _logger.info(
                "connector.salesforce.fields_left_out",
                object_name=name,
                fields_left_out=len(candidates[name]) - len(found),
                extra_fields_left_out=len(missing),
            )
    return plans, snapshot


async def _load_snapshot(
    client: SalesforceClient, candidates: dict[str, list[dict[str, Any]]]
) -> AccessSnapshot:
    objects = name_list(candidates)
    hideable = [
        f"{name}.{field['name']}"
        for name, fields in candidates.items()
        for field in fields
        if field.get("permissionable") is not False
    ]
    field_permissions: list[dict[str, Any]] = []
    for chunk in batched(hideable, _FIELDS_PER_QUERY):
        field_permissions += await client.query(
            "SELECT ParentId, Field FROM FieldPermissions "
            f"WHERE PermissionsRead = true AND Field IN ({name_list(chunk)}) "
            f"AND SobjectType IN ({objects})"
        )
    return AccessSnapshot.build(
        # Permission sets that need an activated session do not count: it may not be active.
        assignments=await client.query(
            "SELECT AssigneeId, PermissionSetId, ExpirationDate FROM PermissionSetAssignment "
            "WHERE IsActive = true AND IsRevoked = false AND Assignee.IsActive = true "
            "AND Assignee.UserType = 'Standard' AND PermissionSet.HasActivationRequired = false"
        ),
        object_permissions=await client.query(
            "SELECT ParentId, SobjectType, PermissionsViewAllRecords FROM ObjectPermissions "
            f"WHERE PermissionsRead = true AND SobjectType IN ({objects})"
        ),
        field_permissions=field_permissions,
        models=await client.query(
            "SELECT QualifiedApiName, InternalSharingModel FROM EntityDefinition "
            f"WHERE QualifiedApiName IN ({objects})"
        ),
        now=datetime.now(UTC),
    )


async def load_shares(
    client: SalesforceClient, name: str, record_ids: Iterable[str]
) -> dict[str, list[dict[str, Any]]]:
    table, record_column, level = SHARE_TABLES[name]
    shares: dict[str, list[dict[str, Any]]] = {}
    for chunk in batched(record_ids, _IDS_PER_QUERY):
        for row in await client.query(
            f"SELECT {record_column}, UserOrGroupId, {level} FROM {table} "
            f"WHERE {record_column} IN ({id_list(chunk)})"
        ):
            shares.setdefault(row[record_column], []).append(row)
    return shares


async def extend_directory(
    client: SalesforceClient, directory: Directory, group_ids: Iterable[str]
) -> None:
    """Add the named groups with everything nested in them, and the roles they refer to."""
    waiting = sorted(set(group_ids) - directory.loaded)
    for _ in range(_MAX_GROUP_DEPTH):
        if not waiting:
            break
        found: set[str] = set()
        for chunk in batched(waiting, _IDS_PER_QUERY):
            ids = id_list(chunk)
            for row in await client.query(
                f"SELECT Id, Type, RelatedId FROM Group WHERE Id IN ({ids})"
            ):
                directory.groups[row["Id"]] = (str(row["Type"]), row.get("RelatedId"))
            for row in await client.query(
                f"SELECT GroupId, UserOrGroupId FROM GroupMember WHERE GroupId IN ({ids})"
            ):
                member = str(row["UserOrGroupId"])
                directory.members.setdefault(row["GroupId"], set()).add(member)
                if member.startswith("00G"):
                    found.add(member)
            directory.loaded.update(chunk)
        waiting = sorted(found - directory.loaded)
    kinds = {kind for kind, _ in directory.groups.values()}
    if kinds - {"Regular", "Queue"} and not directory.users:
        await _load_roles(client, directory)


async def _load_roles(client: SalesforceClient, directory: Directory) -> None:
    for row in await client.query("SELECT Id, ParentRoleId FROM UserRole"):
        if row.get("ParentRoleId"):
            directory.child_roles.setdefault(row["ParentRoleId"], set()).add(row["Id"])
    for row in await client.query(
        "SELECT Id, UserRoleId FROM User WHERE IsActive = true AND UserType = 'Standard'"
    ):
        directory.users.add(row["Id"])
        if row.get("UserRoleId"):
            directory.role_users.setdefault(row["UserRoleId"], set()).add(row["Id"])


async def load_emails(client: SalesforceClient, user_ids: Iterable[str]) -> dict[str, str]:
    """Addresses that the person confirmed to Salesforce.

    Without the permission to read that mark nobody has an address: an admin can type any
    address into a user record, so an unconfirmed one must not open anything.
    """
    emails: dict[str, str] = {}
    for chunk in batched(sorted(user_ids), _IDS_PER_QUERY):
        ids = id_list(chunk)
        try:
            rows = await client.query(
                "SELECT UserId FROM TwoFactorMethodsInfo "
                f"WHERE HasUserVerifiedEmailAddress = true AND UserId IN ({ids})"
            )
        except (ConnectorContentError, ConnectorPermissionError):
            _logger.warning("connector.salesforce.verified_emails_not_readable")
            return {}
        verified = {row["UserId"] for row in rows}
        for row in await client.query(f"SELECT Id, Email FROM User WHERE Id IN ({ids})"):
            if row["Id"] in verified and row.get("Email"):
                emails[row["Id"]] = str(row["Email"])
    return emails
