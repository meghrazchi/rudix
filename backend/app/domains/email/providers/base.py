"""Abstract email provider interface."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field

from app.domains.email.safe_text import header_text

# Answers that another attempt may change; every other 4xx stays wrong however often it is sent.
_RETRYABLE_CLIENT_ERRORS = frozenset({408, 409, 425, 429})


@dataclass
class EmailMessage:
    to_address: str
    subject: str
    html_body: str
    from_address: str
    from_name: str
    reply_to: str | None = None
    text_body: str | None = None
    headers: dict[str, str] = field(default_factory=dict)
    # The same key for every attempt of one message, so a provider that supports it (or a
    # mailbox that drops a repeated Message-ID) shows the message once.
    idempotency_key: str | None = None

    def __post_init__(self) -> None:
        self.subject = header_text(self.subject)
        self.from_name = header_text(self.from_name)
        self.reply_to = header_text(self.reply_to) if self.reply_to else None


@dataclass
class SendResult:
    success: bool
    provider_message_id: str | None = None
    error_detail: str | None = None
    # False: the provider refused the message itself, so sending it again cannot help.
    retryable: bool = True


def is_retryable_status(status_code: int) -> bool:
    return status_code >= 500 or status_code in _RETRYABLE_CLIENT_ERRORS


class AbstractEmailProvider(ABC):
    @abstractmethod
    async def send(self, message: EmailMessage) -> SendResult:
        """Send a single transactional email. Never raise: return a SendResult."""
        ...

    @property
    @abstractmethod
    def provider_name(self) -> str: ...
