"""Operator choices of one apply run, stored in ``job.parameters["apply"]`` (R17-07, R17-08).

``mapping`` is the optional member mapping file: ``{"members": {"old@x": "new@y" | null},
"reassign_to": "owner@z"}``. A null target drops the member. Rows of a dropped member are
reassigned to ``reassign_to``, which must be a member that stays in the import. Addresses are
normalized like every other address on the platform (trimmed, lower case).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.domains.portability.services.import_.sinks import normalize_email

PARAMETERS_KEY = "apply"
MAX_MAPPED_MEMBERS = 5000


class MappingError(ValueError):
    """The mapping file is not valid."""


class MemberMapping(BaseModel):
    model_config = ConfigDict(extra="forbid")

    members: dict[str, str | None] = Field(default_factory=dict, max_length=MAX_MAPPED_MEMBERS)
    reassign_to: str | None = Field(default=None, max_length=255)

    def normalized(self) -> MemberMapping:
        members: dict[str, str | None] = {}
        for source, target in self.members.items():
            members[normalize_email(source)] = None if target is None else normalize_email(target)
        reassign = None if self.reassign_to is None else normalize_email(self.reassign_to)
        addresses = [*members, *(a for a in members.values() if a)]
        if reassign is not None:
            addresses.append(reassign)
        if any("@" not in a or len(a) > 255 for a in addresses):
            raise MappingError("The mapping file holds an invalid email address.")
        return MemberMapping(members=members, reassign_to=reassign)


class ApplyOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mapping: MemberMapping = Field(default_factory=MemberMapping)
    send_set_password_emails: bool = False


def parse_mapping(data: Mapping[str, Any] | None) -> MemberMapping:
    """Validate a mapping document (JSON object); ``None`` means no mapping."""
    if data is None:
        return MemberMapping()
    try:
        return MemberMapping.model_validate(dict(data)).normalized()
    except ValidationError as exc:
        raise MappingError("The mapping file is not valid.") from exc


def options_from_parameters(parameters: Mapping[str, Any] | None) -> ApplyOptions:
    raw = dict((parameters or {}).get(PARAMETERS_KEY) or {})
    try:
        options = ApplyOptions.model_validate(raw)
    except ValidationError as exc:
        raise MappingError("The apply options are not valid.") from exc
    return ApplyOptions(
        mapping=options.mapping.normalized(),
        send_set_password_emails=options.send_set_password_emails,
    )


def attach_options(parameters: Mapping[str, Any] | None, options: ApplyOptions) -> dict[str, Any]:
    """The job ``parameters`` document with the apply options stored (for the apply request)."""
    merged = dict(parameters or {})
    merged[PARAMETERS_KEY] = options.model_dump(mode="json")
    return merged
