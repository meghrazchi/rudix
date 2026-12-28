"""Operator choices of one apply run, stored in ``job.parameters["apply"]`` (R17-07, R17-08).

``mapping`` is the optional member mapping file: ``{"members": {"old@x": "new@y" | null},
"reassign_to": "owner@z", "allow_existing": ["a@x"]}``. A null target drops the member. Rows of
a dropped member are reassigned to ``reassign_to``, which must be a member that stays in the
import. ``allow_existing`` lists the addresses of users that already exist on the platform and
may be enrolled (owner audience only). Addresses are normalized like every other address on
the platform (trimmed, lower case).

``audience`` says who asked for the import: ``operator`` (the CLI, trusted: every member that
matches an existing user is enrolled) or ``owner`` (the HTTP API: existing users are enrolled
only when listed in ``allow_existing``, never as owner, and the acting user becomes the owner).
The default is ``owner``, the safe one; the CLI sets ``operator`` explicitly. ``owner_email``
names the owner of the new organization when the archive keeps none (operator audience).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.domains.portability.services.import_.sinks import normalize_email

PARAMETERS_KEY = "apply"
MAX_MAPPED_MEMBERS = 5000
Audience = Literal["owner", "operator"]


class MappingError(ValueError):
    """The mapping file is not valid."""


class MemberMapping(BaseModel):
    model_config = ConfigDict(extra="forbid")

    members: dict[str, str | None] = Field(default_factory=dict, max_length=MAX_MAPPED_MEMBERS)
    reassign_to: str | None = Field(default=None, max_length=255)
    allow_existing: list[str] = Field(default_factory=list, max_length=MAX_MAPPED_MEMBERS)

    def normalized(self) -> MemberMapping:
        members: dict[str, str | None] = {}
        for source, target in self.members.items():
            members[normalize_email(source)] = None if target is None else normalize_email(target)
        reassign = None if self.reassign_to is None else normalize_email(self.reassign_to)
        allowed = sorted({normalize_email(a) for a in self.allow_existing})
        addresses = [*members, *(a for a in members.values() if a), *allowed]
        if reassign is not None:
            addresses.append(reassign)
        if any("@" not in a or len(a) > 255 for a in addresses):
            raise MappingError("The mapping file holds an invalid email address.")
        return MemberMapping(members=members, reassign_to=reassign, allow_existing=allowed)


class ApplyOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mapping: MemberMapping = Field(default_factory=MemberMapping)
    send_set_password_emails: bool = False
    audience: Audience = "owner"
    owner_email: str | None = Field(default=None, max_length=255)

    def normalized(self) -> ApplyOptions:
        owner = None if self.owner_email is None else normalize_email(self.owner_email)
        if owner is not None and ("@" not in owner or len(owner) > 255):
            raise MappingError("The owner address is not valid.")
        return self.model_copy(update={"mapping": self.mapping.normalized(), "owner_email": owner})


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
    return options.normalized()


def attach_options(parameters: Mapping[str, Any] | None, options: ApplyOptions) -> dict[str, Any]:
    """The job ``parameters`` document with the apply options stored (for the apply request)."""
    merged = dict(parameters or {})
    merged[PARAMETERS_KEY] = options.normalized().model_dump(mode="json")
    return merged
