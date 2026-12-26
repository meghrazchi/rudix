"""A scripted judge provider shared by the judge tests (R18-06)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from typing import Any

from app.core.llm_call_tracing import build_llm_call_trace, trace_llm_call


def reply(score: float = 1.0, supported: list[bool] | None = None) -> str:
    return json.dumps(
        {
            "claims": [
                {"claim": f"claim {index}", "supported": value, "rationale": "because"}
                for index, value in enumerate(supported or [])
            ],
            "rationale": "short",
            "score": score,
        }
    )


class Response:
    def __init__(self, content: str) -> None:
        self.content = content


class ScriptedJudge:
    """``script`` holds replies or exceptions used one per call; then ``default(request)``."""

    def __init__(self, default: Callable[[Any], str] | None = None) -> None:
        self.default = default or (lambda request: reply(1.0, [True]))
        self.script: list[str | Exception] = []
        self.requests: list[Any] = []
        self.providers: list[str | None] = []
        self.in_flight = 0
        self.max_in_flight = 0

    def get_chat_provider(self, provider: str | None = None) -> ScriptedJudge:
        self.providers.append(provider)
        return self

    async def complete(self, request: Any) -> Response:
        self.requests.append(request)
        self.in_flight += 1
        self.max_in_flight = max(self.max_in_flight, self.in_flight)
        try:
            await asyncio.sleep(0)
            step = self.script.pop(0) if self.script else self.default(request)
            if isinstance(step, Exception):
                raise step
            trace_llm_call(
                build_llm_call_trace(
                    operation="chat",
                    provider="openai",
                    model=request.model,
                    organization_id=None,
                    input_tokens=100,
                    output_tokens=20,
                )
            )
            return Response(step)
        finally:
            self.in_flight -= 1
