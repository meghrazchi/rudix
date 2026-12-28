"""Capture provider: writes each message as a JSON file (0.9.0, A1; development and test only).

Used by the integration Playwright suite, which reads verification and reset links from
``EMAIL_CAPTURE_DIR``. Startup refuses ``EMAIL_PROVIDER=capture`` outside development and
test (``validate_account_security``); the constructor checks again so a misconfigured
process cannot write mail bodies to disk in staging or production.
"""

from __future__ import annotations

import asyncio
import json
import os
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from app.core.config import Environment, settings
from app.core.logging import get_logger
from app.domains.email.providers.base import AbstractEmailProvider, EmailMessage, SendResult

_logger = get_logger("email.provider.capture")
_ALLOWED_ENVIRONMENTS = frozenset({Environment.development, Environment.test})


class CaptureProviderNotAllowed(RuntimeError):
    """The capture provider was requested outside development and test."""


class CaptureEmailProvider(AbstractEmailProvider):
    def __init__(self, directory: str, *, environment: Environment | None = None) -> None:
        active = environment or settings.environment
        if active not in _ALLOWED_ENVIRONMENTS:
            raise CaptureProviderNotAllowed(
                "EMAIL_PROVIDER=capture is only allowed in development and test"
            )
        self._directory = Path(directory)

    @property
    def provider_name(self) -> str:
        return "capture"

    @property
    def directory(self) -> Path:
        return self._directory

    def _write(self, message_id: str, payload: dict[str, str]) -> None:
        self._directory.mkdir(parents=True, exist_ok=True)
        target = self._directory / f"{payload['created_at'].replace(':', '')}-{message_id}.json"
        temporary = target.with_suffix(".tmp")
        temporary.write_text(json.dumps(payload), encoding="utf-8")
        os.replace(temporary, target)

    async def send(self, message: EmailMessage) -> SendResult:
        message_id = uuid4().hex
        payload = {
            "to": message.to_address,
            "subject": message.subject,
            "html": message.html_body,
            "text": message.text_body or "",
            "created_at": datetime.now(UTC).isoformat(),
        }
        try:
            await asyncio.to_thread(self._write, message_id, payload)
        except OSError as exc:
            _logger.warning("email.capture.write_failed", error_type=type(exc).__name__)
            return SendResult(success=False, error_detail="capture write failed")
        _logger.info("email.capture.sent", message_id=message_id)
        return SendResult(success=True, provider_message_id=message_id)
