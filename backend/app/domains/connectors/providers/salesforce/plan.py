"""What to read from one Salesforce object, and the SOQL for it.

SOQL is built only from names that the org's own description returned and that match a strict
pattern, from checked ids, and from timestamps. No setting reaches a query as text.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Any

from app.domains.connectors.providers.salesforce.access import AccessSnapshot
from app.domains.connectors.sdk.content_hash import hash_dict
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorProviderUnavailableError,
)

ARTICLE_SUFFIX = "__kav"
LANGUAGE = re.compile(r"[a-z]{2,3}(?:_[A-Za-z0-9]{2,8})?")
_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,79}")
_ID = re.compile(r"[A-Za-z0-9]{18}")

_FIELDS: dict[str, tuple[str, ...]] = {
    "Knowledge": ("Title", "ArticleNumber", "Summary"),
    "Case": (
        "CaseNumber",
        "Subject",
        "Status",
        "Priority",
        "Type",
        "Reason",
        "Origin",
        "CreatedDate",
        "ClosedDate",
        "Description",
    ),
    "Account": (
        "Name",
        "AccountNumber",
        "Type",
        "Industry",
        "Website",
        "BillingCity",
        "BillingCountry",
        "NumberOfEmployees",
        "Description",
    ),
    "Opportunity": (
        "Name",
        "StageName",
        "Amount",
        "CurrencyIsoCode",
        "Probability",
        "CloseDate",
        "Type",
        "LeadSource",
        "NextStep",
        "Description",
    ),
}
_TITLE_FIELDS: dict[str, tuple[str, ...]] = {
    "Knowledge": ("Title",),
    "Case": ("CaseNumber", "Subject"),
    "Account": ("Name",),
    "Opportunity": ("Name",),
}
# Left out: ids of other records and people, files, and encrypted or compound values.
_TEXT_TYPES = frozenset(
    {
        "boolean",
        "combobox",
        "currency",
        "date",
        "datetime",
        "double",
        "email",
        "int",
        "long",
        "multipicklist",
        "percent",
        "phone",
        "picklist",
        "string",
        "textarea",
        "time",
        "url",
    }
)


@dataclass(frozen=True)
class PlanField:
    name: str
    label: str
    type: str
    html: bool


@dataclass(frozen=True)
class ObjectPlan:
    name: str
    label: str
    fields: tuple[PlanField, ...]
    title_fields: tuple[str, ...]
    # "open", "private", or "unknown": the organization-wide default for internal users.
    sharing: str
    # Articles only: the relation to the data categories, and the "visible in app" field.
    categories: str | None
    has_app_flag: bool
    lists_deleted: bool

    @property
    def is_article(self) -> bool:
        return self.name.endswith(ARTICLE_SUFFIX)

    @property
    def article_parent(self) -> str:
        """The object that stays the same over all versions of an article."""
        return self.name.removesuffix("v")

    @property
    def digest(self) -> str:
        """Changes when the text or the way access is decided would change."""
        return hash_dict(asdict(self))[:16]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ObjectPlan:
        values = dict(data)
        values["fields"] = tuple(PlanField(**entry) for entry in values["fields"])
        values["title_fields"] = tuple(values["title_fields"])
        return cls(**values)


def object_kind(name: str) -> str:
    return "Knowledge" if name.endswith(ARTICLE_SUFFIX) else name


def candidate_fields(
    description: Mapping[str, Any], extra: Mapping[str, tuple[str, ...]]
) -> list[dict[str, Any]]:
    """Wanted fields that exist, that the sign-in may read, and that hold their own text.

    Calculated fields are left out: a formula can show values of records the reader may not
    open, and it changes without a new modification time.
    """
    kind = object_kind(str(description.get("name")))
    known = {entry["name"]: entry for entry in description["fields"]}
    wanted = [*_FIELDS[kind], *extra.get(kind, ())]
    if kind == "Knowledge":
        # The body of an article is in fields the customer made.
        wanted += [n for n, f in known.items() if f.get("custom") and f.get("type") == "textarea"]
    return [
        known[name]
        for name in dict.fromkeys(wanted)
        if name in known
        and _NAME.fullmatch(name)
        and known[name].get("type") in _TEXT_TYPES
        and not known[name].get("calculated")
    ]


def build_plan(
    description: Mapping[str, Any],
    candidates: list[dict[str, Any]],
    snapshot: AccessSnapshot,
    *,
    lists_deleted: bool,
) -> ObjectPlan:
    name = str(description["name"])
    readable = [
        entry
        for entry in candidates
        # Without the flag, treat the field as one that can be hidden.
        if entry.get("permissionable") is False
        or snapshot.all_readers_see(name, str(entry["name"]))
    ]
    labels = [str(entry.get("label") or entry["name"]) for entry in readable]
    fields = tuple(
        PlanField(
            name=entry["name"],
            label=label if labels.count(label) == 1 else f"{label} ({entry['name']})",
            type=entry["type"],
            html=bool(entry.get("htmlFormatted")),
        )
        for entry, label in zip(readable, labels, strict=True)
    )
    names = {field.name for field in fields}
    return ObjectPlan(
        name=name,
        label=str(description.get("label") or name),
        fields=fields,
        title_fields=tuple(n for n in _TITLE_FIELDS[object_kind(name)] if n in names),
        sharing=snapshot.sharing(name),
        categories=_category_relation(description),
        has_app_flag=any(e["name"] == "IsVisibleInApp" for e in description["fields"]),
        lists_deleted=lists_deleted,
    )


def _category_relation(description: Mapping[str, Any]) -> str | None:
    for relation in description.get("childRelationships") or ():
        child = str(relation.get("childSObject") or "")
        name = str(relation.get("relationshipName") or "")
        if child.endswith("__DataCategorySelection") and _NAME.fullmatch(name):
            return name
    return None


# -- SOQL ---------------------------------------------------------------------------


def checked_id(value: Any) -> str:
    if not isinstance(value, str) or _ID.fullmatch(value) is None:
        raise ConnectorProviderUnavailableError("Salesforce returned a record without a valid id")
    return value


def id_list(ids: Iterable[str]) -> str:
    return ", ".join(f"'{checked_id(value)}'" for value in ids)


def name_list(names: Iterable[str]) -> str:
    """Object names, or ``Object.Field`` names."""
    checked = list(names)
    for name in checked:
        if any(_NAME.fullmatch(part) is None for part in name.split(".")):
            raise ConnectorContentError("Salesforce field name is not valid")
    return ", ".join(f"'{name}'" for name in checked)


def _time(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _select(plan: ObjectPlan) -> str:
    columns = ["Id", "SystemModstamp", *(field.name for field in plan.fields)]
    if plan.is_article:
        columns += ["KnowledgeArticleId", "Language"]
        if plan.has_app_flag:
            columns.append("IsVisibleInApp")
        if plan.categories:
            columns.append(f"(SELECT DataCategoryName FROM {plan.categories})")
    return f"SELECT {', '.join(columns)} FROM {plan.name}"


def page_query(plan: ObjectPlan, *, since: datetime | None, after: str, limit: int) -> str:
    """One page in id order. It needs no server-side cursor, so it survives any pause."""
    conditions = ["PublishStatus = 'Online'"] if plan.is_article else []
    if since is not None:
        conditions.append(f"SystemModstamp >= {_time(since)}")
    if after:
        conditions.append(f"Id > '{checked_id(after)}'")
    where = f" WHERE {' AND '.join(conditions)}" if conditions else ""
    return f"{_select(plan)}{where} ORDER BY Id LIMIT {limit}"


def record_query(plan: ObjectPlan, record_id: str, language: str | None) -> str:
    if plan.is_article:
        if LANGUAGE.fullmatch(language or "") is None:
            raise ConnectorContentError("Salesforce item id is not valid")
        where = (
            f"PublishStatus = 'Online' AND KnowledgeArticleId = '{checked_id(record_id)}'"
            f" AND Language = '{language}'"
        )
    else:
        where = f"Id = '{checked_id(record_id)}'"
    return f"{_select(plan)} WHERE {where}"


def id_query(name: str, *, since: datetime | None, after: str, limit: int) -> str:
    if _NAME.fullmatch(name) is None:
        raise ConnectorContentError("Salesforce object name is not valid")
    conditions = [f"SystemModstamp >= {_time(since)}"] if since is not None else []
    if after:
        conditions.append(f"Id > '{checked_id(after)}'")
    where = f" WHERE {' AND '.join(conditions)}" if conditions else ""
    return f"SELECT Id FROM {name}{where} ORDER BY Id LIMIT {limit}"


def online_query(plan: ObjectPlan, article_ids: Iterable[str]) -> str:
    return (
        f"SELECT KnowledgeArticleId, Language FROM {plan.name} "
        f"WHERE PublishStatus = 'Online' AND KnowledgeArticleId IN ({id_list(article_ids)})"
    )
