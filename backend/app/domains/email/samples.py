"""Harmless sample values for the preview and the test message on the admin page."""

from __future__ import annotations

from app.domains.email.account.catalog import MESSAGES, message_name
from app.domains.email.safe_text import frontend_url

# The link goes to the page without a token: it shows what the button looks like, no more.
_LINKS = {
    "invite": "/accept-invite",
    "password_reset": "/reset-password",
    "verify_email": "/verify-email",
}
_EXPIRY_MINUTES = {"invite": 7 * 24 * 60, "password_reset": 60, "verify_email": 24 * 60}

_ACCOUNT: dict[str, object] = {
    "org_name": "Example Company",
    "recipient_name": "Alex Example",
    "actor_name": "Sam Sample",
    "member_name": "Kim Sample",
    "key_name": "Example key",
    "role": "member",
    "old_role": "member",
    "new_role": "admin",
    "occurred_at": "2030-01-15 09:30",
}
_OTHER: dict[str, dict[str, object]] = {
    "automation_result.html": {"names": ["Weekly summary", "Contract check"], "more": 0},
    "billing_warning.html": {
        "warning_message": "Your organization has used 80% of its monthly questions.",
    },
    "connector_sync_failure.html": {
        "connector_name": "Example connector",
        "failed_at": "2030-01-15 09:30 UTC",
        "error_summary": "The connection has expired.",
    },
    "contact_submission.html": {
        "full_name": "Alex Example",
        "work_email": "alex@example.com",
        "company": "Example Company",
        "role_title": "Team lead",
        "use_case": "Questions about contracts",
        "team_size": "11-50",
        "message": "This is a sample message.",
        "source": "website",
    },
    "security_alert.html": {
        "alert_message": "This is a sample alert.",
        "occurred_at": "2030-01-15 09:30 UTC",
    },
    "upload_failure.html": {
        "document_name": "example.pdf",
        "error_summary": "The file is protected with a password.",
    },
}
_OTHER_LINKS: dict[str, tuple[str, str]] = {
    "billing_warning.html": ("billing_url", "/settings"),
    "connector_sync_failure.html": ("connector_url", "/connectors"),
    "security_alert.html": ("action_url", "/settings"),
    "upload_failure.html": ("document_url", "/documents"),
}


def sample_context(template_name: str) -> dict[str, object]:
    name = message_name(template_name)
    if name is None:
        context: dict[str, object] = {
            "org_name": "Example Company",
            "recipient_name": "Alex Example",
            "results_url": frontend_url("/automations"),
            "manage_url": frontend_url("/automations"),
            **_OTHER.get(template_name, {}),
        }
        if template_name in _OTHER_LINKS:
            key, path = _OTHER_LINKS[template_name]
            context[key] = frontend_url(path)
        return context
    if not MESSAGES[name].token_link:
        return dict(_ACCOUNT)
    return {
        **_ACCOUNT,
        "action_url": frontend_url(_LINKS[name]),
        "expiry_minutes": _EXPIRY_MINUTES[name],
    }
