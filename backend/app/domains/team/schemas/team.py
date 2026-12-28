from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator

TeamInviteRole = Literal[
    "admin",
    "member",
    "viewer",
    "reviewer",
    "developer",
    "security_admin",
    "billing_admin",
]
TeamMemberStatus = Literal["active", "invited", "disabled", "suspended", "unknown"]


class TeamMemberResponse(BaseModel):
    member_id: str
    user_id: str | None
    name: str
    email: str
    role: str
    custom_role_id: str | None = None
    status: TeamMemberStatus
    created_at: datetime | None
    updated_at: datetime | None


class TeamMemberDetailResponse(TeamMemberResponse):
    is_active: bool
    provisioned_by: str


class TeamMemberListResponse(BaseModel):
    items: list[TeamMemberResponse]
    total: int
    limit: int
    offset: int


class InviteTeamMemberRequest(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    role: TeamInviteRole = "member"
    name: str | None = Field(default=None, max_length=255)

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        normalized = value.strip().lower()
        if "@" not in normalized or normalized.startswith("@") or normalized.endswith("@"):
            raise ValueError("email must be a valid address")
        return normalized

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        return stripped if stripped else None


class InviteTeamMemberResponse(BaseModel):
    member: TeamMemberResponse
    invited: bool


class UpdateTeamMemberRoleRequest(BaseModel):
    role: TeamInviteRole | None = None
    custom_role_id: str | None = None


class TeamMemberRemoveResponse(BaseModel):
    removed: bool = True


class SetMemberPasswordRequest(BaseModel):
    # The length and the other rules come from the password policy (AUTH_PASSWORD_*).
    password: str = Field(min_length=1, max_length=1024)


class SetMemberPasswordResponse(BaseModel):
    member_id: str
    password_set: bool = True
