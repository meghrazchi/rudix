"""Token profile resolution (docs/roadmap/TOKEN_EFFICIENCY_PLAN.md)."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from app.application.chat.pipeline import cache_keys
from app.core import token_profile
from app.core.config import Settings, settings
from app.core.token_profile import (
    PROFILE_VALUES,
    PROFILED_SETTINGS,
    active_profile,
    effective_token_settings,
    held_back_settings,
    set_organization_profile,
    token_flag,
    token_int,
    token_profile_scope,
    token_setting,
)
from app.domains.evaluations.services.setting_overrides import (
    OVERRIDABLE_SETTINGS,
    apply_setting_overrides,
    validate_setting_overrides,
)


@pytest.fixture(autouse=True)
def _nothing_explicit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(token_profile, "explicit_settings", lambda: frozenset())
    monkeypatch.setattr(settings, "token_profile", "standard")


def _explicit(monkeypatch: pytest.MonkeyPatch, *names: str) -> None:
    monkeypatch.setattr(token_profile, "explicit_settings", lambda: frozenset(names))


def test_the_default_profile_changes_nothing() -> None:
    assert Settings.model_fields["token_profile"].default == "standard"
    assert PROFILE_VALUES["standard"] == {}
    assert effective_token_settings() == {
        name: getattr(settings, name) for name in PROFILED_SETTINGS
    }


@pytest.mark.parametrize("profile", ["balanced", "economy"])
def test_every_profile_value_is_valid_for_its_setting(profile: str) -> None:
    values = dict(PROFILE_VALUES[profile])
    checked = Settings.__pydantic_validator__.validate_assignment
    for name, value in values.items():
        candidate = settings.model_copy()
        checked(candidate, name, value)
        assert getattr(candidate, name) == value
        assert value != Settings.model_fields[name].default


def test_only_settings_from_the_environment_count_as_explicit() -> None:
    assert token_profile._EXPLICIT <= PROFILED_SETTINGS


def test_explicit_settings_reads_the_startup_set(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.undo()
    assert token_profile.explicit_settings() == token_profile._EXPLICIT


def test_the_deployment_profile_applies_outside_a_scope(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "token_profile", "balanced")
    set_organization_profile("economy")  # no scope: nothing to set
    assert active_profile() == "balanced"
    assert token_flag("chat_lean_prompt_enabled") is True
    assert token_int("chat_answer_max_output_tokens") == 4096


def test_the_organization_choice_wins_over_the_deployment_profile(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "token_profile", "economy")
    with token_profile_scope("standard"):
        assert active_profile() == "standard"
        assert token_flag("chat_lean_prompt_enabled") is False
    with token_profile_scope() as active:
        assert active_profile() == "economy"
        set_organization_profile("balanced")
        assert active.organization_profile == "balanced"
        assert token_int("chat_answer_max_output_tokens") == 4096


def test_an_unknown_stored_profile_falls_back_to_the_deployment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "token_profile", "balanced")
    with token_profile_scope("from-a-later-release"):
        assert active_profile() == "balanced"


def test_an_explicit_setting_wins_over_the_profile(monkeypatch: pytest.MonkeyPatch) -> None:
    _explicit(monkeypatch, "chat_lean_prompt_enabled", "chat_answer_max_output_tokens")
    monkeypatch.setattr(settings, "chat_answer_max_output_tokens", 900)
    with token_profile_scope("balanced"):
        assert token_flag("chat_lean_prompt_enabled") is False
        assert token_int("chat_answer_max_output_tokens") == 900
        assert token_flag("chat_adaptive_rewrite_enabled") is True
    assert held_back_settings("balanced") == [
        "chat_answer_max_output_tokens",
        "chat_lean_prompt_enabled",
    ]
    assert held_back_settings("standard") == []


def test_a_setting_outside_the_profiles_is_read_as_is() -> None:
    with token_profile_scope("economy"):
        assert token_setting("retrieval_final_top_k") == settings.retrieval_final_top_k


@pytest.mark.isolation
def test_concurrent_runs_never_share_a_profile() -> None:
    async def run(profile: str) -> list[str]:
        seen = []
        with token_profile_scope():
            await asyncio.sleep(0)
            set_organization_profile(profile)
            await asyncio.sleep(0)
            seen.append(active_profile())
            # Tasks started in the run read the same profile.
            seen.append(await asyncio.create_task(_active()))
        return seen

    async def _active() -> str:
        return active_profile()

    async def both() -> Any:
        return await asyncio.gather(run("balanced"), run("economy"))

    assert asyncio.run(both()) == [["balanced"] * 2, ["economy"] * 2]
    assert active_profile() == "standard"


def test_an_evaluation_override_wins_over_everything(monkeypatch: pytest.MonkeyPatch) -> None:
    _explicit(monkeypatch, "chat_answer_max_output_tokens")
    overrides = validate_setting_overrides(
        {"token_profile": "balanced", "chat_lean_prompt_enabled": False}
    )
    with token_profile_scope("economy"):
        with apply_setting_overrides(overrides):
            assert active_profile() == "balanced"
            assert token_flag("chat_lean_prompt_enabled") is False
            assert token_flag("chat_adaptive_rewrite_enabled") is True
            # Explicit in the deployment, not overridden: the deployment's value.
            assert token_int("chat_answer_max_output_tokens") == 0
        assert active_profile() == "economy"
        assert token_flag("chat_lean_prompt_enabled") is True


def test_an_unknown_profile_override_is_refused() -> None:
    with pytest.raises(ValueError, match="invalid value for token_profile"):
        validate_setting_overrides({"token_profile": "tiny"})


def test_every_chat_and_agent_switch_of_a_profile_can_be_evaluated() -> None:
    graph = {name for name in PROFILED_SETTINGS if name.startswith("graph_")}
    assert PROFILED_SETTINGS - graph <= OVERRIDABLE_SETTINGS


def test_the_answer_cache_key_follows_the_profile() -> None:
    before = cache_keys._answer_settings()
    with token_profile_scope("balanced"):
        balanced = cache_keys._answer_settings()
    with token_profile_scope("economy"):
        economy = cache_keys._answer_settings()
    assert before != balanced != economy != before
    # Agent and graph switches never reach a chat answer; every other one is in the key.
    for name in PROFILED_SETTINGS:
        assert (name in before) is not name.startswith(("agent_", "graph_")), name
        if name in before:
            assert economy[name] == PROFILE_VALUES["economy"][name]
