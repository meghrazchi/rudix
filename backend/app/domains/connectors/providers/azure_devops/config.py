"""The connection's settings and the ids of projects and items. No I/O."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from app.domains.connectors.sdk.content_hash import hash_dict
from app.domains.connectors.services.provider_adapter import ConnectorContentError

DEFAULT_HISTORY_MONTHS = 12
MAX_HISTORY_MONTHS = 120
MAX_PROJECTS = 100
MAX_ID = 2**31 - 1  # Microsoft numbers work items and pull requests with 32 bits

_ORGANIZATION = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,47}[A-Za-z0-9])?"
_GUID = r"[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}"
_PROJECT = re.compile(f"({_ORGANIZATION})/({_GUID})")
_NUMBER = re.compile(r"[1-9][0-9]{0,9}")


@dataclass(frozen=True, order=True)
class ProjectRef:
    """One project, written ``<organization>/<project id>`` in lower case."""

    organization: str
    project_id: str

    @property
    def key(self) -> str:
        return f"{self.organization}/{self.project_id}"


def is_organization(value: object) -> bool:
    """Microsoft: letters, digits, and hyphens, no hyphen at an end, under 50 characters."""
    return isinstance(value, str) and re.fullmatch(_ORGANIZATION, value) is not None


def guid(value: object) -> str | None:
    """The id in lower case, or None when it is not one."""
    if isinstance(value, str) and re.fullmatch(_GUID, value):
        return value.lower()
    return None


def number(value: object) -> int | None:
    """A work item or pull request number from an id or from an answer."""
    text = str(value) if isinstance(value, int | str) and not isinstance(value, bool) else ""
    if _NUMBER.fullmatch(text) and int(text) <= MAX_ID:
        return int(text)
    return None


def parse_project(value: object) -> ProjectRef | None:
    match = _PROJECT.fullmatch(str(value or "").strip())
    return ProjectRef(match[1].lower(), match[2].lower()) if match else None


def _flag(config: Mapping[str, Any], name: str, default: bool) -> bool:
    value = config.get(name)
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text not in {"true", "false"}:
        raise ConnectorContentError(f"Azure DevOps setting {name} must be true or false")
    return text == "true"


def _months(config: Mapping[str, Any]) -> int:
    value = config.get("history_months")
    if value is None or value == "":
        return DEFAULT_HISTORY_MONTHS
    text = str(value).strip()
    if re.fullmatch(r"[0-9]{1,3}", text) is None or not 1 <= int(text) <= MAX_HISTORY_MONTHS:
        raise ConnectorContentError(
            f"Azure DevOps setting history_months must be 1 to {MAX_HISTORY_MONTHS}"
        )
    return int(text)


@dataclass(frozen=True)
class AzureDevOpsSettings:
    projects: tuple[ProjectRef, ...]
    include_wikis: bool
    include_work_items: bool
    include_files: bool
    include_pull_requests: bool
    history_months: int

    @classmethod
    def load(cls, config: Mapping[str, Any], provider_source_id: str | None) -> AzureDevOpsSettings:
        """Settings of a run; a job for one source syncs only that project."""
        if provider_source_id:
            chosen: list[object] = [provider_source_id]
        else:
            raw = config.get("projects")
            chosen = [entry for entry in raw if entry] if isinstance(raw, list | tuple) else []
        if not chosen:
            raise ConnectorContentError("No Azure DevOps project is selected; choose at least one")
        if len(chosen) > MAX_PROJECTS:
            raise ConnectorContentError(
                f"At most {MAX_PROJECTS} Azure DevOps projects fit in one connection"
            )
        projects: set[ProjectRef] = set()
        for entry in chosen:
            project = parse_project(entry)
            if project is None:
                raise ConnectorContentError(
                    "Azure DevOps projects must be given as organization/project id"
                )
            projects.add(project)
        if len({project.organization for project in projects}) > 1:
            raise ConnectorContentError(
                "Choose projects of one Azure DevOps organization; connect again for another one"
            )
        settings = cls(
            projects=tuple(sorted(projects)),
            include_wikis=_flag(config, "include_wikis", True),
            include_work_items=_flag(config, "include_work_items", True),
            include_files=_flag(config, "include_files", True),
            include_pull_requests=_flag(config, "include_pull_requests", False),
            history_months=_months(config),
        )
        if not (settings.reads_git or settings.include_work_items):
            raise ConnectorContentError("Choose at least one kind of Azure DevOps content to sync")
        return settings

    @property
    def reads_git(self) -> bool:
        return self.include_wikis or self.include_files or self.include_pull_requests

    def fingerprint(self) -> str:
        """Changes when another set of items would be synced."""
        return hash_dict(
            [
                [project.key for project in self.projects],
                self.include_wikis,
                self.include_work_items,
                self.include_files,
                self.include_pull_requests,
                self.history_months,
            ]
        )[:16]

    def history_start(self, now: datetime) -> datetime:
        return now - timedelta(days=self.history_months * 365 // 12)
