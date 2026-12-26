"""Content checks of tool calls with side effects (1.9.0, R19-07).

The outbound guard may refuse a call or ask for an approval. Such an approval covers exactly
the content that was checked: the approval request keeps a keyed digest of the arguments, and a
call with other arguments needs an approval of its own. Without the key the digest does not
help to guess an argument that was redacted for the approver.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from typing import Any

from app.application.ai_security.outbound_guard import Decision, Verdict
from app.core.config import settings
from app.domains.agents.schemas import ToolCall

CLAIM = "content_check"


class ContentRefusedError(Exception):
    """The organization's security policy does not let the arguments leave."""

    def __init__(self, verdict: Verdict) -> None:
        super().__init__(verdict.message)
        self.verdict = verdict


def _digest(call: ToolCall) -> str:
    content = json.dumps(
        [call.organization_id, call.run_id, call.tool_name, call.arguments],
        sort_keys=True,
        ensure_ascii=False,
        default=str,
    )
    key = b"agent-approval-content:" + settings.app_auth_secret.get_secret_value().encode()
    return hmac.new(key, content.encode(), hashlib.sha256).hexdigest()


def needs_approval(verdict: Verdict | None) -> bool:
    return verdict is not None and verdict.decision is Decision.require_approval


def approval_claim(call: ToolCall, verdict: Verdict | None) -> dict[str, Any]:
    """What the approval request records about the check; empty when it asked for nothing."""
    if verdict is None or not needs_approval(verdict):
        return {}
    return {
        CLAIM: {
            "digest": _digest(call),
            "policy_ids": [str(item) for item in verdict.policy_ids],
            "finding_count": verdict.event.output_finding_count,
        }
    }


def covers_content(request_payload: Any, call: ToolCall) -> bool:
    claim = request_payload.get(CLAIM) if isinstance(request_payload, dict) else None
    digest = claim.get("digest") if isinstance(claim, dict) else None
    return isinstance(digest, str) and hmac.compare_digest(digest, _digest(call))
