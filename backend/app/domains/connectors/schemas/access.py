"""Who can see an item in its source, as reported by a connector.

An adapter puts one ``ItemAccess`` on every item it returns. Rules:

- ``public_in_source``: everybody in the customer's workspace can open it there.
- ``restricted``: only the listed people and groups. An empty list means nobody.
- ``unknown``: the source did not tell. It is treated as closed, never as open.

A partly readable list is ``restricted`` with the known readers, or ``unknown``; it is never
``public_in_source``. Groups are sent by id; the adapter returns their members from
``fetch_group_members``, so a membership change does not touch the items.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class ItemAccessMode(StrEnum):
    public_in_source = "public_in_source"
    restricted = "restricted"
    unknown = "unknown"


class SourceAccessPolicy(StrEnum):
    # Access is stored and reported; documents follow collections and roles only.
    record_only = "record_only"
    # People see what they can see in the source.
    enforced = "enforced"
    # An admin decided that everyone in the organization may see this source.
    open = "open"


class AccessPrincipalKind(StrEnum):
    user = "user"
    group = "group"


class AccessPrincipal(BaseModel):
    """A person or group of the source."""

    model_config = ConfigDict(frozen=True)

    kind: AccessPrincipalKind
    # The provider's stable id, not a display name.
    provider_id: str = Field(min_length=1, max_length=255)
    # People only, and only an address the provider itself has verified.
    email: str | None = Field(default=None, max_length=320)
    # People only: the source was asked and has no verified address for this person now, so a
    # stored one ends. False with no email: the source did not say, and a stored one stays.
    email_ended: bool = False

    @field_validator("provider_id")
    @classmethod
    def _trim_id(cls, value: str) -> str:
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("provider_id must not be blank")
        return trimmed

    @field_validator("email")
    @classmethod
    def _normalize_email(cls, value: str | None) -> str | None:
        return (value or "").strip().lower() or None

    @model_validator(mode="after")
    def _groups_have_no_email(self) -> AccessPrincipal:
        if self.kind is AccessPrincipalKind.group and self.email is not None:
            raise ValueError("a group must not carry an email; return its members instead")
        return self

    @classmethod
    def user(
        cls, provider_id: str, email: str | None = None, *, email_ended: bool = False
    ) -> AccessPrincipal:
        return cls(
            kind=AccessPrincipalKind.user,
            provider_id=provider_id,
            email=email,
            email_ended=email_ended and not email,
        )

    @classmethod
    def group(cls, provider_id: str) -> AccessPrincipal:
        return cls(kind=AccessPrincipalKind.group, provider_id=provider_id)


class ItemAccess(BaseModel):
    model_config = ConfigDict(frozen=True)

    mode: ItemAccessMode
    readers: tuple[AccessPrincipal, ...] = ()

    @model_validator(mode="after")
    def _only_restricted_has_readers(self) -> ItemAccess:
        if self.readers and self.mode is not ItemAccessMode.restricted:
            raise ValueError("only restricted access lists readers")
        return self

    @classmethod
    def public(cls) -> ItemAccess:
        return cls(mode=ItemAccessMode.public_in_source)

    @classmethod
    def restricted(cls, readers: Iterable[AccessPrincipal]) -> ItemAccess:
        """Readers without duplicates; an entry with an email wins over one without."""
        unique: dict[tuple[str, str], AccessPrincipal] = {}
        for reader in readers:
            key = (reader.kind.value, reader.provider_id)
            if key not in unique or unique[key].email is None:
                unique[key] = reader
        return cls(
            mode=ItemAccessMode.restricted, readers=tuple(unique[key] for key in sorted(unique))
        )

    @classmethod
    def unknown(cls) -> ItemAccess:
        return cls(mode=ItemAccessMode.unknown)

    def narrowed_by(self, other: ItemAccess) -> ItemAccess:
        """What both allow, never more than one of them. Readers are compared by id, so a
        group and a person in it count as different, which can only close something."""
        if ItemAccessMode.unknown in (self.mode, other.mode):
            return ItemAccess.unknown()
        if self.mode is ItemAccessMode.public_in_source:
            return other
        if other.mode is ItemAccessMode.public_in_source:
            return self
        shared = {(reader.kind, reader.provider_id) for reader in other.readers}
        return ItemAccess.restricted(
            reader for reader in self.readers if (reader.kind, reader.provider_id) in shared
        )

    def digest(self) -> str:
        """Stable hash of the mode and the readers, whatever their order."""
        readers = sorted([r.kind.value, r.provider_id, r.email or ""] for r in self.readers)
        material = json.dumps([self.mode.value, readers], separators=(",", ":"))
        return hashlib.sha256(material.encode("utf-8")).hexdigest()


class GroupMembers(BaseModel):
    """The people of one group. Nested groups are flattened by the adapter."""

    model_config = ConfigDict(frozen=True)

    group_id: str = Field(min_length=1, max_length=255)
    members: tuple[AccessPrincipal, ...] = ()

    @model_validator(mode="after")
    def _members_are_people(self) -> GroupMembers:
        if any(member.kind is not AccessPrincipalKind.user for member in self.members):
            raise ValueError("group members must be people; flatten nested groups")
        return self
