"""Renders the emails: account emails in six languages, all others from their own template."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from app.domains.email.account.catalog import ACCOUNT_TEMPLATES, message_name
from app.domains.email.account.render import AccountMessage, build_account_message
from app.domains.email.safe_text import frontend_url, header_text, own_link
from app.domains.email.services.plain_text import html_to_text

_TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"
_ACCOUNT_LAYOUT = "account_message.html"

_env = Environment(
    loader=FileSystemLoader(str(_TEMPLATES_DIR)),
    autoescape=select_autoescape(["html"]),
    trim_blocks=True,
    lstrip_blocks=True,
)

# v090-C1: the only templates admins may preview or test-send. The layouts are never a message
# on their own.
EMAIL_TEMPLATE_ALLOWLIST: tuple[str, ...] = tuple(
    sorted(
        (
            "automation_result.html",
            "billing_warning.html",
            "connector_sync_failure.html",
            "contact_submission.html",
            "onboarding_reminder.html",
            "security_alert.html",
            "upload_failure.html",
            *ACCOUNT_TEMPLATES,
        )
    )
)


@dataclass(frozen=True)
class RenderedEmail:
    subject: str
    html: str
    text: str


def is_allowlisted_template(template_name: str) -> bool:
    return template_name in EMAIL_TEMPLATE_ALLOWLIST


def _own_links_only(context: Mapping[str, object]) -> dict[str, object]:
    """Links in a message lead to the configured frontend; any other one is left out."""
    checked = {
        key: own_link(value) if key.endswith("_url") else value for key, value in context.items()
    }
    return {**checked, "frontend_base_url": frontend_url()}


def _account_text(message: AccountMessage) -> str:
    facts = "\n".join(f"{label}: {value}" for label, value in message.facts)
    action = f"{message.action_label}:\n{message.action_url}" if message.action_url else None
    blocks = [
        message.title,
        message.greeting,
        *message.paragraphs,
        facts,
        action,
        message.expiry,
        message.note,
        f"--\n{message.reason}",
    ]
    return "\n\n".join(block for block in blocks if block) + "\n"


def render_email(
    template_name: str,
    context: Mapping[str, object],
    *,
    subject: str | None = None,
    language: str | None = None,
) -> RenderedEmail:
    """Subject, HTML, and plain text of one email.

    An account email brings its own subject in the reader's language; ``subject`` replaces it
    only for another purpose (a test, an import). Raises ``jinja2.TemplateNotFound`` for an
    unknown template.
    """
    values = _own_links_only(context)
    name = message_name(template_name)
    if name is None:
        title = header_text(subject or str(values.get("subject") or "Rudix"))
        html = _env.get_template(template_name).render(**{**values, "subject": title})
        return RenderedEmail(subject=title, html=html, text=html_to_text(html))
    message = build_account_message(name, values, language=language)
    title = header_text(subject or message.subject)
    html = _env.get_template(_ACCOUNT_LAYOUT).render(
        **{
            **values,
            "subject": title,
            "message": message,
            "language": message.language,
            "direction": message.direction,
        }
    )
    return RenderedEmail(subject=title, html=html, text=_account_text(message))


def render_email_template(template_name: str, context: dict[str, object]) -> str:
    """The HTML of a template; missing optional values stay empty."""
    return render_email(template_name, context).html
