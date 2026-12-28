"""SMTP email provider using Python's smtplib (async via executor)."""

from __future__ import annotations

import asyncio
import smtplib
import ssl
import uuid
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from functools import partial

from app.core.logging import get_logger
from app.domains.email.providers.base import AbstractEmailProvider, EmailMessage, SendResult
from app.domains.email.safe_text import provider_error

_logger = get_logger("email.provider.smtp")


def _is_permanent(exc: Exception) -> bool:
    """A 5xx answer to this message or this address: the server will not change its mind."""
    if isinstance(exc, smtplib.SMTPRecipientsRefused):
        return all(code >= 500 for code, _text in exc.recipients.values())
    if isinstance(exc, smtplib.SMTPAuthenticationError):
        return False
    return isinstance(exc, smtplib.SMTPResponseException) and exc.smtp_code >= 500


class SMTPEmailProvider(AbstractEmailProvider):
    def __init__(
        self,
        host: str,
        port: int,
        username: str | None,
        password: str | None,
        use_tls: bool,
        timeout_seconds: float,
        ca_file: str | None = None,
    ) -> None:
        self._host = host
        self._port = port
        self._username = username
        self._password = password
        self._use_tls = use_tls
        self._timeout = timeout_seconds
        self._ca_file = ca_file

    @property
    def provider_name(self) -> str:
        return "smtp"

    def _tls_context(self) -> ssl.SSLContext:
        """Checks the certificate and the host name; ``ca_file`` is trusted in addition."""
        context = ssl.create_default_context()
        if self._ca_file:
            context.load_verify_locations(cafile=self._ca_file)
        return context

    def _connect(self) -> smtplib.SMTP:
        if self._use_tls and self._port == 465:
            return smtplib.SMTP_SSL(
                self._host, self._port, timeout=self._timeout, context=self._tls_context()
            )
        return smtplib.SMTP(self._host, self._port, timeout=self._timeout)

    def _send_sync(self, message: EmailMessage) -> SendResult:
        msg = MIMEMultipart("alternative")
        msg["Subject"] = message.subject
        msg["From"] = f"{message.from_name} <{message.from_address}>"
        msg["To"] = message.to_address
        if message.reply_to:
            msg["Reply-To"] = message.reply_to
        message_id = f"<{message.idempotency_key or uuid.uuid4().hex}@rudix>"
        msg["Message-ID"] = message_id

        if message.text_body:
            msg.attach(MIMEText(message.text_body, "plain", "utf-8"))
        msg.attach(MIMEText(message.html_body, "html", "utf-8"))

        try:
            with self._connect() as server:
                if self._use_tls and self._port != 465:
                    server.starttls(context=self._tls_context())
                if self._username and self._password:
                    server.login(self._username, self._password)
                server.sendmail(message.from_address, [message.to_address], msg.as_string())
            return SendResult(success=True, provider_message_id=message_id)
        except Exception as exc:
            _logger.warning("email.smtp.send_error", error_type=type(exc).__name__)
            return SendResult(
                success=False,
                error_detail=provider_error(str(exc), recipient=message.to_address),
                retryable=not _is_permanent(exc),
            )

    async def send(self, message: EmailMessage) -> SendResult:
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, partial(self._send_sync, message))
