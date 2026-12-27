"""From a sentence to a filled card (AU-09). The model is a fake with a chosen reply."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import select

from app.application.automations import drafting
from app.application.automations.utility_call import UtilityReply
from app.core.config import settings
from app.domains.automations.recipes import registry
from app.domains.automations.services.request_words import asks_for_automation
from app.domains.chat.services.aux_llm import AuxCallUsage
from app.models.automation import Automation, AutomationOrgSettings
from app.models.collection import Collection
from app.models.usage import UsageEvent
from tests.automation_api_support import Api
from tests.automation_support import NOW, add_connection

pytest_plugins = [
    "tests.automation_support",
    "tests.automation_api_support",
    "tests.cov_http3_support",
]
pytestmark = pytest.mark.both_dialects
SENTENCE = "Every Monday at 7: tell me what is new in Contracts"


class Model:
    def __init__(self) -> None:
        self.reply: dict[str, Any] | None = {}
        self.error: Exception | None = None
        self.prompts: list[str] = []

    async def __call__(self, *, prompt: str, system: str, **_: Any) -> UtilityReply:
        self.prompts.append(prompt + system)
        if self.error is not None:
            raise self.error
        usage = AuxCallUsage(
            model_name="small",
            provider_key="fake",
            prompt_tokens=40,
            completion_tokens=10,
            cost_usd=Decimal("0.001"),
        )
        return UtilityReply(self.reply, usage)


@pytest.fixture
def model(monkeypatch: pytest.MonkeyPatch) -> Model:
    fake = Model()
    monkeypatch.setattr(drafting, "call_utility", fake)
    return fake


async def _draft(api: Api, text: str = SENTENCE, who: str = "member", **body: Any) -> Any:
    answer = await api.call(
        "POST", "/draft", who=who, json={"text": text, "timezone": "Europe/Berlin"} | body
    )
    assert answer.status_code == 200, answer.text
    return answer.json()


async def _collection(api: Api, name: str, **values: Any) -> Collection:
    row = Collection(
        organization_id=api.world.organization_id,
        name=name,
        owner_id=api.world.user_id("owner"),
        **values,
    )
    api.world.session.add(row)
    await api.world.session.commit()
    return row


@pytest.mark.asyncio
async def test_a_sentence_fills_the_card_and_saves_nothing(api: Api, model: Model) -> None:
    contracts = await _collection(api, "Contracts")
    model.reply = {
        "recipe": "weekly_changes",
        "name": "New contracts",
        "place": "contracts",
        "schedule": {"kind": "weekly", "weekday": "monday", "time": "07:00", "day": None},
        "recipients": ["somebody@example.test"],
    }
    body = await _draft(api)
    draft = body["draft"]
    assert (body["matched"], body["notes"]) == (True, [])
    assert (draft["recipe_key"], draft["name"]) == ("weekly_changes", "New contracts")
    assert draft["settings"]["scope"]["collection_ids"] == [str(contracts.id)]
    schedule = draft["schedule"]
    assert (schedule["time"], schedule["weekday"]) == ("07:00", "monday")
    assert schedule["timezone"] == "Europe/Berlin"
    assert "example.test" not in str(body)
    session = api.world.session
    assert (await session.execute(select(Automation))).first() is None
    row = (await session.execute(select(AutomationOrgSettings))).scalar_one()
    assert (row.budget_month, row.budget_used_usd) == ("2026-12", 0.001)
    event = (await session.execute(select(UsageEvent))).scalar_one()
    assert (event.event_type, event.input_tokens) == ("automation.utility", 40)
    assert "Contracts" not in str(event.metadata_json)
    # The recipe for admins is not offered to a member, also not to the model.
    assert "source_problems" not in model.prompts[0]


@pytest.mark.asyncio
async def test_repeat_this_and_normal_questions_ask_no_model(api: Api, model: Model) -> None:
    question = "Which contracts end in the next 3 months, and who is responsible for them?"
    body = await _draft(api, question, repeat_question=True)
    assert body["draft"]["settings"]["question"] == question
    assert body["draft"]["name"].endswith("...") and len(body["draft"]["name"]) <= 63
    assert body["draft"]["schedule"]["timezone"] == "Europe/Berlin"
    assert await _draft(api, question) == {"matched": False, "draft": None, "notes": []}
    assert model.prompts == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("reply", "recipe", "notes"),
    [
        ({"recipe": "none"}, None, []),
        (None, "repeat_question", ["not_understood"]),
        ({"recipe": "send_everything"}, "repeat_question", ["not_understood"]),
        ({"recipe": "source_problems"}, "repeat_question", ["not_understood"]),
        ({"recipe": "topic_watch"}, "repeat_question", ["not_understood"]),
        ({"recipe": "topic_watch", "topic": "Acme"}, "topic_watch", []),
        ({"recipe": "dates_ahead", "days": 14, "place": 5, "name": " "}, "dates_ahead", []),
        ({"recipe": "repeat_question", "question": "What is new?"}, "repeat_question", []),
        ({"recipe": "repeat_question"}, "repeat_question", []),
        ({"recipe": "weekly_changes", "place": "Moon"}, "weekly_changes", ["place_not_found"]),
        (
            {"recipe": "weekly_changes", "schedule": {"kind": "on_change"}},
            "weekly_changes",
            ["time_not_understood"],
        ),
        (
            {"recipe": "weekly_changes", "schedule": {"time": "noon"}},
            "weekly_changes",
            ["time_not_understood"],
        ),
        ({"recipe": "weekly_changes", "schedule": "monday"}, "weekly_changes", []),
    ],
)
async def test_every_field_of_the_reply_is_checked(
    api: Api, model: Model, reply: dict[str, Any] | None, recipe: str | None, notes: list[str]
) -> None:
    model.reply = reply
    body = await _draft(api)
    assert body["matched"] is (recipe is not None)
    assert (body["draft"]["recipe_key"] if recipe else None) == recipe
    assert body["notes"] == notes


@pytest.mark.asyncio
async def test_only_a_place_the_person_can_see_is_found(api: Api, model: Model) -> None:
    session = api.world.session
    await _collection(api, "Board papers", access_policy="admin_only")
    drive = await add_connection(api.world, "Team Drive")
    await add_connection(api.world, "Old Drive", status="revoked")
    for place, found in (
        ("Board papers", False),
        ("team drive", True),
        ("drive", True),
        ("Old Drive", False),
    ):
        model.reply = {"recipe": "weekly_changes", "place": place}
        body = await _draft(api)
        assert (body["notes"] == []) is found, place
    scope = {"mode": "connections", "connection_ids": [str(drive.id)]}
    model.reply = {"recipe": "weekly_changes", "place": "drive"}
    body = await _draft(api)
    assert {k: body["draft"]["settings"]["scope"][k] for k in scope} == scope
    # Two places fit: the person chooses.
    await add_connection(api.world, "Drive of Sales")
    assert (await _draft(api))["notes"] == ["place_not_found"]
    assert (await session.execute(select(Automation))).first() is None


@pytest.mark.asyncio
async def test_without_money_or_model_the_sentence_is_kept(
    api: Api, model: Model, monkeypatch: pytest.MonkeyPatch
) -> None:
    model.error = RuntimeError("provider secret")
    assert (await _draft(api))["notes"] == ["not_understood"]
    assert len(model.prompts) == 1
    monkeypatch.setattr(settings, "automation_org_monthly_budget_usd", 0)
    body = await _draft(api)
    assert (body["draft"]["recipe_key"], len(model.prompts)) == ("repeat_question", 1)
    monkeypatch.setattr(settings, "automations_disabled_recipes", "weekly_changes")
    monkeypatch.setattr(settings, "automation_org_monthly_budget_usd", 5)
    model.error, model.reply = None, {"recipe": "weekly_changes"}
    assert (await _draft(api))["notes"] == ["not_understood"]
    assert registry.is_disabled("weekly_changes")
    assert api.clock["now"] - NOW == timedelta(0)


@pytest.mark.parametrize(
    "text",
    [
        "Every Monday: what is new in Contracts?",
        "Tell me when a price list changes",
        "Give me a weekly summary",
        "Jeden Montag: Was ist neu in Verträge?",
        "Sag mir, wenn sich eine Preisliste ändert",
        "Erinnere mich an ablaufende Verträge",
        "Chaque lundi, les nouveautés des contrats",
        "Préviens-moi quand un contrat change",
        "Cada lunes: qué hay de nuevo",
        "Avísame cuando cambie un contrato",
        "هر دوشنبه بگو چه چیزی تازه است",
        "وقتی قراردادی عوض شد به من خبر بده",
        "كل أسبوع ملخص للعقود",
        "أخبرني عندما يتغير عقد",
    ],
)
def test_requests_are_seen_in_six_languages(text: str) -> None:
    assert asks_for_automation(text)


@pytest.mark.parametrize(
    "text",
    [
        "Who approves travel above 500 EUR?",
        "Wer genehmigt Reisen über 500 EUR?",
        "Qui approuve les voyages ?",
        "¿Quién aprueba los viajes?",
        "چه کسی سفر را تایید می‌کند؟",
        "من يوافق على السفر؟",
    ],
)
def test_normal_questions_are_not(text: str) -> None:
    assert not asks_for_automation(text)
