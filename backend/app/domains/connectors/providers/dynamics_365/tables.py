"""The tables that are read, and what the environment says about them.

A ``Plan`` is a table with only the columns this environment has and does not protect with
column security: a text goes to every reader of the record, who may not see a secured column.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from typing import Any

from app.domains.connectors.providers.dynamics_365.client import (
    DynamicsClient,
    DynamicsNotFoundError,
    build_query,
    checked_id,
)
from app.domains.connectors.providers.dynamics_365.config import Settings
from app.domains.connectors.services.provider_adapter import (
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
)


@dataclass(frozen=True)
class Column:
    name: str
    label: str
    # May hold HTML.
    rich: bool = False


@dataclass(frozen=True)
class Table:
    logical_name: str
    entity_set: str
    key: str
    label: str
    # Columns of the title, joined by ": ".
    title: tuple[str, ...]
    columns: tuple[Column, ...]
    # Which rows are synced; the rest does not exist for Rudix.
    condition: str = ""
    has_history: bool = False


NOTES = Table(
    "annotation",
    "annotations",
    "annotationid",
    "Note",
    ("subject",),
    (Column("subject", "Subject"), Column("notetext", "Text", rich=True)),
)
TABLES: dict[str, Table] = {
    "knowledge": Table(
        "knowledgearticle",
        "knowledgearticles",
        "knowledgearticleid",
        "Article",
        ("title",),
        (
            Column("title", "Title"),
            Column("articlepublicnumber", "Article number"),
            Column("_languagelocaleid_value", "Language"),
            Column("keywords", "Keywords"),
            Column("description", "Summary", rich=True),
            Column("content", "Content", rich=True),
        ),
        # 3 is Published. The root row only groups the versions and languages of an article.
        condition="statecode eq 3 and isrootarticle eq false",
    ),
    "case": Table(
        "incident",
        "incidents",
        "incidentid",
        "Case",
        ("ticketnumber", "title"),
        (
            Column("ticketnumber", "Case number"),
            Column("title", "Title"),
            Column("statuscode", "Status"),
            Column("prioritycode", "Priority"),
            Column("casetypecode", "Type"),
            Column("description", "Description", rich=True),
        ),
        has_history=True,
    ),
    "account": Table(
        "account",
        "accounts",
        "accountid",
        "Account",
        ("name",),
        (
            Column("name", "Name"),
            Column("accountnumber", "Account number"),
            Column("industrycode", "Industry"),
            Column("websiteurl", "Website"),
            Column("address1_city", "City"),
            Column("address1_country", "Country"),
            Column("description", "Description", rich=True),
        ),
    ),
    "opportunity": Table(
        "opportunity",
        "opportunities",
        "opportunityid",
        "Opportunity",
        ("name",),
        (
            Column("name", "Name"),
            Column("statuscode", "Status"),
            Column("estimatedvalue", "Estimated value"),
            Column("estimatedclosedate", "Estimated close"),
            Column("closeprobability", "Probability in percent"),
            Column("currentsituation", "Current situation", rich=True),
            Column("customerneed", "Customer need", rich=True),
            Column("proposedsolution", "Proposed solution", rich=True),
            Column("description", "Description", rich=True),
        ),
        has_history=True,
    ),
}
KIND_BY_LOGICAL_NAME = {table.logical_name: kind for kind, table in TABLES.items()}
NOTES_KIND = "note"


@dataclass(frozen=True)
class Plan:
    kind: str
    columns: tuple[str, ...]
    tracked: bool
    read_privilege: str
    with_notes: bool
    digest: str

    @property
    def table(self) -> Table:
        return NOTES if self.kind == NOTES_KIND else TABLES[self.kind]

    def to_dict(self) -> dict[str, Any]:
        return {**asdict(self), "columns": list(self.columns)}

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> Plan:
        return cls(**{**value, "columns": tuple(value["columns"])})


def attribute_name(column: str) -> str:
    """The attribute behind a lookup property such as ``_languagelocaleid_value``."""
    return column[1:-6] if column.startswith("_") else column


async def _definition(client: DynamicsClient, table: Table) -> tuple[tuple[str, ...], bool, str]:
    query = build_query(
        select="ChangeTrackingEnabled,OwnershipType,Privileges",
        expand="Attributes($select=LogicalName,IsSecured,IsValidForRead)",
    )
    try:
        data = await client.definition(table.logical_name, query)
    except DynamicsNotFoundError:
        raise ConnectorPermissionError(
            f"This environment has no table for: {table.label}. Leave it out, or install the "
            "Dynamics 365 app that brings it."
        ) from None
    attributes, privileges = data.get("Attributes"), data.get("Privileges")
    if not isinstance(attributes, list) or not isinstance(privileges, list):
        raise ConnectorProviderUnavailableError("A Dynamics 365 table description is incomplete.")
    open_names = {
        entry.get("LogicalName")
        for entry in attributes
        if entry.get("IsSecured") is False and entry.get("IsValidForRead") is True
    }
    read = [
        entry.get("PrivilegeId") for entry in privileges if entry.get("PrivilegeType") == "Read"
    ]
    if data.get("OwnershipType") != "UserOwned" or len(read) != 1:
        # The access rules below hold only for records that a user or a team owns.
        raise ConnectorProviderUnavailableError(
            "A Dynamics 365 table has an unexpected owner or read privilege."
        )
    columns = tuple(c.name for c in table.columns if attribute_name(c.name) in open_names)
    return columns, data.get("ChangeTrackingEnabled") is True, checked_id(read[0])


async def load_plans(client: DynamicsClient, settings: Settings) -> dict[str, Plan]:
    """The chosen tables, and the notes when a chosen table takes them."""
    note: Plan | None = None
    if settings.include_notes and settings.content != ("knowledge",):
        columns, tracked, privilege = await _definition(client, NOTES)
        if "notetext" in columns:
            note = Plan(NOTES_KIND, columns, tracked, privilege, False, "")
    plans: dict[str, Plan] = {}
    for kind in settings.content:
        columns, tracked, privilege = await _definition(client, TABLES[kind])
        with_notes = note is not None and kind != "knowledge"
        material = [
            settings.sign_in.origin,
            kind,
            columns,
            note.columns if note is not None and with_notes else (),
        ]
        digest = hashlib.sha256(json.dumps(material).encode()).hexdigest()[:16]
        plans[kind] = Plan(kind, columns, tracked, privilege, with_notes, digest)
    if note is not None:
        plans[NOTES_KIND] = note
    return plans
