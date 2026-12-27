"""A1: ask the same question again and show the answer when something changed (AU-06).

No model call while question, settings, and the readable documents are the same as in the
last successful run. A question with words such as "this week" also changes with the week.
"""

from __future__ import annotations

import hashlib
import json
import re

from pydantic import Field, field_validator

from app.core.config import settings
from app.domains.automations.recipes.base import (
    Answer,
    Outcome,
    Recipe,
    RecipeSettings,
    RunContext,
)
from app.domains.automations.recipes.parts import answer_part, notice_part
from app.domains.automations.schemas.choices import Schedule
from app.domains.automations.services.places import read_place, resolve_place
from app.shared.scheduling import zone

VERSION = 1

# Words that mean something else next week, in the six languages of the app. A miss costs
# only one thing: without a changed document the answer is not asked for again.
_RELATIVE = re.compile(
    r"\b(today|tomorrow|yesterday|now|current(ly)?|upcoming|recent(ly)?|latest|soon"
    r"|(this|next|last|past|coming) (\w+ )?(day|week|month|quarter|year)s?"
    r"|heute|morgen|gestern|aktuell\w*|derzeit|bald|(diese|nächste|letzte|kommende)\w* "
    r"(\w+ )?(tag|woche|monat|quartal|jahr)\w*"
    r"|aujourd'hui|demain|hier|actuel\w*|bientôt|(cette|ce|cet) (semaine|mois|trimestre|année)"
    r"|(semaine|mois|trimestre|année) (prochaine?|derni[eè]re?)|prochaine?s?|derni[eè]re?s?"
    r"|hoy|mañana|ayer|actual\w*|pronto|(esta|este) (semana|mes|trimestre|año)"
    r"|(próxim|últim)[oa]s?)\b"
    r"|امروز|فردا|دیروز|هفته|ماه|امسال|اکنون|فعلی|آینده|گذشته"
    r"|اليوم|غد|أمس|الأسبوع|أسبوع|الشهر|شهر|السنة|الآن|الحالي|القادم|الماضي",
    re.IGNORECASE,
)


class RepeatQuestionSettings(RecipeSettings):
    question: str = Field(min_length=3, max_length=2000)

    @field_validator("question")
    @classmethod
    def _trimmed(cls, value: str) -> str:
        text = " ".join(value.split())
        if len(text) < 3:
            raise ValueError("write a question")
        return text


def is_relative(question: str) -> bool:
    return _RELATIVE.search(question) is not None


def _digest(*parts: object) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()


def _basis(answer: Answer, markers: dict[str, str]) -> list[str]:
    """What the answer rests on: the cited documents in their present text."""
    cited = sorted({str(citation.document_id) for citation in answer.citations})
    return [f"{document_id}:{markers.get(document_id, '')}" for document_id in cited]


async def run(ctx: RunContext) -> Outcome:
    chosen: RepeatQuestionSettings = ctx.settings
    today = ctx.now.astimezone(zone(ctx.timezone)).date()
    relative = is_relative(chosen.question)
    week = f"{today.isocalendar().year}-{today.isocalendar().week}" if relative else ""

    ids = await resolve_place(
        ctx.sessions,
        principal=ctx.principal,
        organization_id=ctx.organization_id,
        place=chosen.scope,
    )
    fingerprint: str | None = None
    markers: dict[str, str] = {}
    checked = len(ids)
    # Above the limit it asks each time and compares what the answer rests on.
    if len(ids) <= settings.automation_max_seen_documents:
        found = await read_place(
            ctx.sessions,
            principal=ctx.principal,
            organization_id=ctx.organization_id,
            place=chosen.scope,
            document_ids=ids,
        )
        markers = {str(key): facts.marker for key, facts in found.items()}
        checked = len(found)
        fingerprint = _digest(
            VERSION,
            chosen.question,
            chosen.scope.model_dump(mode="json"),
            week,
            sorted(markers.items()),
        )
        if fingerprint == ctx.last_fingerprint:
            return Outcome(news=False, documents_checked=checked, fingerprint=fingerprint)

    question = f"{chosen.question} (Today is {today.isoformat()}.)" if relative else chosen.question
    answer = await ctx.tools.ask(question, scope=chosen.scope)
    basis = _digest(answer.found, _basis(answer, markers) if answer.found else [], week)
    news = basis != ctx.memory.get("basis")
    part = answer_part(answer, role="answer") if answer.found else notice_part("not_found")
    return Outcome(
        news=news,
        parts=(part,) if news else (),
        counts={"answers": 1 if news and answer.found else 0},
        documents_checked=checked,
        fingerprint=fingerprint,
        memory={"basis": basis},
    )


REPEAT_QUESTION = Recipe(
    key="repeat_question",
    version=VERSION,
    settings_model=RepeatQuestionSettings,
    schedules=("daily", "weekdays", "weekly", "monthly", "monthly_first", "manual"),
    default_schedule=Schedule(kind="weekly", weekday="monday"),
    run=run,
)
