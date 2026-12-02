"""Model provider API key shapes, masked wherever free text is logged or stored (1.1.0, R11-09).

Organization owners paste OpenAI (``sk-``, ``sk-proj-``), Anthropic (``sk-ant-``), and Google
(``AIza``) keys into Rudix. A key that reaches a log line, an audit row, a Sentry event, or a
troubleshooting bundle through an error message or a mis-named field is masked to its prefix.
The key-name based redaction (``api_key=``, ``*_secret`` fields) still applies first.
"""

from __future__ import annotations

import re

# Long enough that ordinary words with these prefixes ("sk-learn", "task-...") never match.
PROVIDER_KEY_PATTERN = re.compile(
    r"\b(sk-ant-|sk-|AIza)[A-Za-z0-9_\-]{16,}",
)


def redact_provider_keys(value: str) -> str:
    """``value`` with every provider-key-shaped token replaced by ``<prefix>***``."""
    return PROVIDER_KEY_PATTERN.sub(r"\1***", value)
