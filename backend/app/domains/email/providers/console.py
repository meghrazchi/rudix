"""Console provider: sends nothing and logs that a message was built, never its content."""

from __future__ import annotations

from app.core.logging import get_logger
from app.domains.email.providers.base import AbstractEmailProvider, EmailMessage, SendResult

_logger = get_logger("email.provider.console")


class ConsoleEmailProvider(AbstractEmailProvider):
    @property
    def provider_name(self) -> str:
        return "console"

    async def send(self, message: EmailMessage) -> SendResult:
        _logger.info(
            "email.console.send",
            html_length=len(message.html_body),
            text_length=len(message.text_body or ""),
        )
        return SendResult(success=True, provider_message_id=None)
