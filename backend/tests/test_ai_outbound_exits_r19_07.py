"""No content leaves Rudix around the outbound guard (1.9.0, R19-07).

These tests read the source. When one fails because of a new sender: call the matching function
of ``app/application/ai_security/outbound_points.py`` before the content leaves and add the
caller to ``EXITS``; or, when what is sent is no tenant content, say so in ``NO_CONTENT`` or
``CLIENTS``.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from pathlib import Path

from app.application.ai_security import outbound_points
from app.models.ai_activity import DestinationType

APP = Path(__file__).resolve().parents[1] / "app"

# What sends content or makes it reachable: a method or function name.
SENDERS = {
    "deliver_response",
    "guarded_post",
    "create_answer_share",
    "create_chat_share",
    "create_share_token",
    "_run_with_timeout",  # runs the handler of an agent tool
}
# (file, function that calls a sender) -> the guard function it, or its caller, calls first.
EXITS = {
    ("interfaces/http/bots.py", "_process_and_deliver_event"): "check_bot_answer",
    ("interfaces/http/chat_answer_shares.py", "create_answer_share"): "check_share",
    ("interfaces/http/chat_shares.py", "create_chat_share"): "check_share",
    ("interfaces/http/agent_runs.py", "share_agent_run_trace"): "check_share",
    ("domains/webhooks/services/event_delivery.py", "deliver_event"): "check_webhook",
    ("domains/agents/services/tool_executor.py", "_execute"): "check_tool_call",
}
# Helpers, reached only through the function named here.
INSIDE = {
    ("domains/bots/services/delivery.py", "_send"): "deliver_response",
    ("domains/webhooks/services/event_delivery.py", "_post"): "deliver_event",
}
NO_CONTENT = {
    ("interfaces/http/admin_webhooks.py", "test_webhook"): "a fixed test event",
}
GUARD_OF = {
    DestinationType.bot_channel: "check_bot_answer",
    DestinationType.answer_share: "check_share",
    DestinationType.chat_share: "check_share",
    DestinationType.agent_trace_share: "check_share",
    DestinationType.webhook: "check_webhook",
    DestinationType.mcp_server: "check_tool_call",
}
# Every file that opens an outgoing connection of its own, and what goes through it.
CLIENTS = {
    "clients/factory.py": "shared client of the model providers",
    "domains/ai/providers/factory.py": "model providers",
    "domains/model_provider/services/credential_verifier.py": "a test call with fixed words",
    "domains/ai/providers/rerank/http_adapter.py": "rerank model provider",
    "core/langfuse_tracer.py": "the organization's tracing, redacted (R11-09)",
    "domains/connectors/providers/confluence/adapter.py": "reads a source",
    "domains/connectors/providers/notion/http.py": "reads a source",
    "domains/connectors/providers/google_drive/client.py": "reads a source",
    "domains/connectors/providers/microsoft_sharepoint_onedrive/http.py": "reads a source",
    "domains/connectors/services/oauth_http_client.py": "sign-in with a provider",
    "domains/bots/services/oauth.py": "sign-in with a provider",
    "domains/billing/providers/stripe/client.py": "billing",
    "auth/providers/jwt_jwks_provider.py": "public keys",
    "ops/backup/runner.py": "backup of the vector store",
    "domains/email/providers/postmark.py": "fixed templates without answer text",
    "domains/email/providers/resend.py": "fixed templates without answer text",
    "domains/email/providers/smtp.py": "fixed templates without answer text",
    "core/egress_guard.py": "guarded_post, see SENDERS",
    "domains/bots/services/delivery.py": "deliver_response, see SENDERS",
    "domains/webhooks/services/event_delivery.py": "see EXITS",
    "interfaces/http/admin_webhooks.py": "see NO_CONTENT",
    "domains/agents/services/external_mcp/http_client.py": "handler of a tool, see EXITS",
}
# Connectors with their own client: GET requests, and POST only for searches, batch reads and
# downloads.
CONNECTOR_CLIENTS = {
    f"domains/connectors/providers/{provider}/client.py"
    for provider in (
        "aha",
        "airtable",
        "asana",
        "azure_blob_storage",
        "azure_devops",
        "amazon_s3",
        "basecamp",
        "bitbucket",
        "contentful",
        "gitbook",
        "pipedrive",
        "productboard",
        "shortcut",
        "box",
        "canva",
        "clickup",
        "coda",
        "confluence",
        "discourse",
        "docusign",
        "dropbox",
        "dynamics_365",
        "egnyte",
        "figma",
        "freshdesk",
        "freshservice",
        "front",
        "github",
        "google_cloud_storage",
        "gitlab",
        "gong",
        "guru",
        "help_scout",
        "hubspot",
        "intercom",
        "jira",
        "linear",
        "microsoft_teams",
        "miro",
        "monday",
        "salesforce",
        "servicenow",
        "slack",
        "trello",
        "smartsheet",
        "web_pages",
        "wrike",
        "stack_overflow",
        "zendesk",
        "zoho_crm",
        "zoom",
    )
}
_CONNECTS = re.compile(
    r"\b(?:Async)?Client\(\s*(?:timeout|base_url|transport|verify|limits|\n)|guarded_post\(|smtplib"
    r"|^import (?:requests|aiohttp)|urllib\.request|^import websockets",
    re.MULTILINE,
)
_HTTPX = re.compile(r"httpx\.(?:Async)?Client\(")


def _name(call: ast.Call) -> str:
    function = call.func
    return function.attr if isinstance(function, ast.Attribute) else getattr(function, "id", "")


def _functions(tree: ast.AST) -> Iterator[ast.AsyncFunctionDef | ast.FunctionDef]:
    for node in ast.walk(tree):
        if isinstance(node, ast.AsyncFunctionDef | ast.FunctionDef):
            yield node


def _calls(node: ast.AST) -> list[tuple[int, str]]:
    return [(call.lineno, _name(call)) for call in ast.walk(node) if isinstance(call, ast.Call)]


def _files() -> Iterator[tuple[str, str]]:
    for path in sorted(APP.rglob("*.py")):
        yield str(path.relative_to(APP)), path.read_text()


def _senders() -> dict[tuple[str, str], list[tuple[int, str]]]:
    found = {}
    for name, source in _files():
        helpers = {helper for file, helper in INSIDE if file == name}
        if not any(sender in source for sender in SENDERS):
            continue
        for function in _functions(ast.parse(source)):
            calls = _calls(function)
            if any(called in SENDERS | helpers for _, called in calls):
                found[name, function.name] = calls
    return found


def test_every_sender_is_known() -> None:
    called_inside = {("domains/bots/services/delivery.py", "_post_json")}
    assert set(_senders()) == {*EXITS, *INSIDE, *NO_CONTENT, *called_inside}


def test_every_exit_asks_before_it_sends() -> None:
    senders = _senders()
    for exit_point, guard in EXITS.items():
        calls = senders[exit_point]
        inside = {name for (file, name), by in INSIDE.items() if by == exit_point[1]}
        sent = [line for line, name in calls if name in SENDERS | inside]
        asked = [line for line, name in calls if name == guard]
        assert asked and min(asked) < min(sent), exit_point
        assert callable(getattr(outbound_points, guard))


def test_every_destination_has_a_guard() -> None:
    assert set(GUARD_OF) == set(DestinationType)
    assert set(GUARD_OF.values()) == set(EXITS.values())


def test_no_other_file_opens_a_connection() -> None:
    connects = {
        name for name, source in _files() if _CONNECTS.search(source) or _HTTPX.search(source)
    }
    assert connects == set(CLIENTS) | CONNECTOR_CLIENTS


def test_a_tool_handler_runs_in_one_place() -> None:
    users = [name for name, source in _files() if re.search(r"registered\.handler\b", source)]
    assert users == ["domains/agents/services/tool_executor.py"]
