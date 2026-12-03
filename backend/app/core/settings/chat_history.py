"""Follow-up questions in a chat session (1.2.0, R12-09).

``CHAT_HISTORY_MODE``:

- ``off`` (default until the R12-11 gate): every question is answered on its own, as before;
  no history is read, no summary is written.
- ``condense``: a question asked in a session with earlier turns is rewritten into a
  standalone question before retrieval. A deterministic pass keeps the question unchanged
  when it has no pronoun, follow-up phrase, or ellipsis; otherwise one helper-model call
  (stage ``condense``) rewrites it from the session summary and the last
  ``CHAT_HISTORY_RECENT_TURNS`` turns, each message cut to
  ``CHAT_HISTORY_MESSAGE_MAX_CHARS``. History is untrusted text inside the context boundary;
  only the standalone question goes on to retrieval and the answer prompt.

Every ``CHAT_HISTORY_SUMMARY_EVERY_TURNS`` turns a background task folds the turns older than
the recent window into the session summary (stage ``summary``), capped at
``CHAT_HISTORY_SUMMARY_MAX_TOKENS``. ``CHAT_STAGE_BUDGET_CONDENSE_MS`` bounds the condense call
like the other optional stages (0 = no own budget).
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

ChatHistoryMode = Literal["off", "condense"]


class ChatHistorySettings(BaseModel):
    chat_history_mode: ChatHistoryMode = "off"
    chat_history_recent_turns: int = Field(default=2, ge=1, le=10)
    chat_history_message_max_chars: int = Field(default=2000, ge=200, le=20_000)
    chat_history_condense_max_output_tokens: int = Field(default=256, ge=32, le=2000)
    chat_history_summary_every_turns: int = Field(default=4, ge=1, le=100)
    chat_history_summary_max_tokens: int = Field(default=400, ge=50, le=4000)
    chat_stage_budget_condense_ms: int = Field(default=0, ge=0, le=600_000)
