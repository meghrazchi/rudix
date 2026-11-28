"""Typed contracts for the email administration API (R09-05, v090-C1)."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class EmailDeliveryCounts(BaseModel):
    sent: int = 0
    failed: int = 0
    queued: int = 0


class EmailStatusResponse(BaseModel):
    """Provider status for admins. Never carries a secret value, only whether one is set."""

    enabled: bool
    provider: str
    from_address: str
    from_name: str
    reply_to_set: bool
    provider_configured: bool
    test_send_restricted_to_self: bool
    deliveries_24h: EmailDeliveryCounts = Field(default_factory=EmailDeliveryCounts)


class EmailTemplateItem(BaseModel):
    name: str


class EmailTemplateListResponse(BaseModel):
    items: list[EmailTemplateItem]


class EmailDeliveryLogItem(BaseModel):
    id: str
    event_type: str
    recipient_email: str
    subject: str
    provider: str
    status: str
    attempt_count: int
    provider_message_id: str | None = None
    created_at: datetime | None = None


class EmailDeliveryLogListResponse(BaseModel):
    items: list[EmailDeliveryLogItem]
    total: int
    limit: int
    offset: int
