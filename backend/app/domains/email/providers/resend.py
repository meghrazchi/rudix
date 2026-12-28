"""Resend email provider (https://resend.com)."""

from __future__ import annotations

import httpx

from app.core.logging import get_logger
from app.domains.email.providers.base import (
    AbstractEmailProvider,
    EmailMessage,
    SendResult,
    is_retryable_status,
)
from app.domains.email.safe_text import provider_error

_logger = get_logger("email.provider.resend")
_RESEND_API_URL = "https://api.resend.com/emails"


class ResendEmailProvider(AbstractEmailProvider):
    def __init__(self, api_key: str) -> None:
        self._api_key = api_key

    @property
    def provider_name(self) -> str:
        return "resend"

    async def send(self, message: EmailMessage) -> SendResult:
        payload: dict[str, object] = {
            "from": f"{message.from_name} <{message.from_address}>",
            "to": [message.to_address],
            "subject": message.subject,
            "html": message.html_body,
        }
        if message.text_body:
            payload["text"] = message.text_body
        if message.reply_to:
            payload["reply_to"] = message.reply_to

        headers = {"Authorization": f"Bearer {self._api_key}"}
        if message.idempotency_key:
            headers["Idempotency-Key"] = message.idempotency_key

        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                response = await client.post(
                    _RESEND_API_URL,
                    json=payload,
                    headers=headers,
                )
                if response.status_code in (200, 201):
                    data = response.json()
                    return SendResult(success=True, provider_message_id=data.get("id"))
                # The answer may repeat the address: it is stored without it and never logged.
                detail = provider_error(response.text, recipient=message.to_address)
                _logger.warning("email.resend.send_error", status_code=response.status_code)
                return SendResult(
                    success=False,
                    error_detail=f"HTTP {response.status_code}: {detail}",
                    retryable=is_retryable_status(response.status_code),
                )
        except Exception as exc:
            _logger.warning("email.resend.send_error", error_type=type(exc).__name__)
            return SendResult(
                success=False, error_detail=provider_error(str(exc), recipient=message.to_address)
            )
