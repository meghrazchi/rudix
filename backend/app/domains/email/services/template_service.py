"""Jinja2-based email template renderer."""

from __future__ import annotations

from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

_TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"

_env = Environment(
    loader=FileSystemLoader(str(_TEMPLATES_DIR)),
    autoescape=select_autoescape(["html"]),
    trim_blocks=True,
    lstrip_blocks=True,
)

# Required shared variables every template expects
_SHARED_VARS = ("subject", "frontend_base_url", "org_name")

# v090-C1: the only templates admins may preview or test-send. ``base.html`` is the layout
# every template extends, never a message on its own.
EMAIL_TEMPLATE_ALLOWLIST: tuple[str, ...] = (
    "automation_result.html",
    "billing_warning.html",
    "connector_sync_failure.html",
    "contact_submission.html",
    "invite.html",
    "onboarding_reminder.html",
    "security_alert.html",
    "upload_failure.html",
)


def is_allowlisted_template(template_name: str) -> bool:
    return template_name in EMAIL_TEMPLATE_ALLOWLIST


def render_email_template(template_name: str, context: dict[str, object]) -> str:
    """Render a named template with the given context dict.

    Missing optional variables silently resolve to empty string via Jinja2 Undefined.
    Raises jinja2.TemplateNotFound if the template does not exist.
    """
    template = _env.get_template(template_name)
    return template.render(**context)
