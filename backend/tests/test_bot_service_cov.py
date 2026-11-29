from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import RateLimitRedisFailureMode, settings
from app.domains.bots.services import bot_service as mod
from app.domains.bots.services import rate_limit as rl
from app.domains.bots.services.adapters import BotAskEvent
from app.domains.bots.services.bot_service import BotAskService
from app.domains.bots.services.channel_scopes import resolve_bot_scope
from app.domains.bots.services.rate_limit import (
    BotRateLimitExceededError,
    BotRateLimitService,
    BotRateLimitUnavailableError,
)
from app.domains.chat.schemas.chat import SourceScopeRequest
from app.models.bot import BotInstallation, BotUserMapping
from app.models.enums import OrganizationRole
from app.models.organization import Organization
from app.models.organization_member import OrganizationMember
from app.models.usage import AuditLog
from app.models.user import User


class _Limiter:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.calls = 0

    async def consume(self, **kwargs: Any) -> None:
        self.calls += 1
        if self.error:
            raise self.error


def _event(**overrides: Any) -> BotAskEvent:
    base: dict[str, Any] = {
        "provider": "slack",
        "external_workspace_id": "T1",
        "external_user_id": "U1",
        "question": "What is the leave policy?",
        "thread_id": "th-1",
    }
    base.update(overrides)
    return BotAskEvent(**base)


async def _seed(
    db: AsyncSession,
    *,
    status: str = "enabled",
    mapping_status: str | None = "active",
    user_active: bool = True,
    scope: dict | None = None,
    team_id: str = "",
) -> tuple[Organization, User, BotInstallation]:
    org = Organization(name="Bot Org", slug=f"bot-{uuid4().hex[:8]}")
    db.add(org)
    await db.flush()
    user = User(
        organization_id=org.id,
        external_auth_id=f"bot-{uuid4().hex[:8]}",
        email=f"{uuid4().hex[:6]}@bot.test",
        is_active=user_active,
    )
    db.add(user)
    await db.flush()
    db.add(
        OrganizationMember(
            organization_id=org.id, user_id=user.id, role=OrganizationRole.member.value
        )
    )
    inst = BotInstallation(
        organization_id=org.id,
        provider="slack",
        external_workspace_id="T1",
        external_tenant_id="",
        external_team_id=team_id,
        display_name="Bot",
        status=status,
        default_source_scope_json=scope or {},
        config_json={},
    )
    db.add(inst)
    await db.flush()
    if mapping_status is not None:
        db.add(
            BotUserMapping(
                organization_id=org.id,
                installation_id=inst.id,
                rudix_user_id=user.id,
                external_user_id="U1",
                status=mapping_status,
            )
        )
    await db.commit()
    return org, user, inst


async def _actions(db: AsyncSession) -> list[str]:
    return [r[0] for r in (await db.execute(select(AuditLog.action))).all()]


@pytest.fixture(autouse=True)
def _bots_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "feature_enable_collaboration_bots", True)


@pytest.mark.asyncio
async def test_feature_flag_and_empty_question(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc = BotAskService(rate_limiter=_Limiter())  # type: ignore[arg-type]
    monkeypatch.setattr(settings, "feature_enable_collaboration_bots", False)
    out = await svc.handle_ask_event(db_session, event=_event())
    assert out.ok is False and out.error is not None and out.error.code == "bots_disabled"
    assert out.thread_id == "th-1"

    monkeypatch.setattr(settings, "feature_enable_collaboration_bots", True)
    out = await svc.handle_ask_event(db_session, event=_event(question="   "))
    assert out.error is not None and out.error.code == "empty_question"


@pytest.mark.asyncio
async def test_unknown_workspace_is_not_installed(db_session: AsyncSession) -> None:
    await _seed(db_session)
    svc = BotAskService(rate_limiter=_Limiter())  # type: ignore[arg-type]
    out = await svc.handle_ask_event(db_session, event=_event(external_workspace_id="OTHER"))
    assert out.error is not None and out.error.code == "bot_not_installed"


@pytest.mark.asyncio
async def test_installation_resolution_falls_back_to_workspace_scope(
    db_session: AsyncSession,
) -> None:
    _, _, inst = await _seed(db_session)
    svc = BotAskService(rate_limiter=_Limiter())  # type: ignore[arg-type]
    found = await svc.resolve_installation(
        db_session, event=_event(external_tenant_id="tenant-x", external_team_id="team-x")
    )
    assert found is not None and found.id == inst.id
    assert await svc.resolve_installation(db_session, event=_event(provider="teams")) is None


@pytest.mark.asyncio
async def test_rejections_are_audited_with_codes(db_session: AsyncSession) -> None:
    svc = BotAskService(rate_limiter=_Limiter())  # type: ignore[arg-type]

    await _seed(db_session, status="disabled")
    out = await svc.handle_ask_event(db_session, event=_event())
    assert out.error is not None and out.error.code == "bot_disabled"
    assert "bots.ask.rejected_disabled" in await _actions(db_session)


@pytest.mark.asyncio
async def test_unmapped_and_inactive_mapping_rejected(db_session: AsyncSession) -> None:
    svc = BotAskService(rate_limiter=_Limiter())  # type: ignore[arg-type]
    await _seed(db_session, mapping_status=None)
    out = await svc.handle_ask_event(db_session, event=_event())
    assert out.error is not None and out.error.code == "bot_user_not_mapped"
    assert "bots.ask.rejected_unmapped_user" in await _actions(db_session)


@pytest.mark.asyncio
async def test_disabled_mapping_is_rejected(db_session: AsyncSession) -> None:
    svc = BotAskService(rate_limiter=_Limiter())  # type: ignore[arg-type]
    await _seed(db_session, mapping_status="disabled")
    out = await svc.handle_ask_event(db_session, event=_event())
    assert out.error is not None and out.error.code == "bot_user_not_mapped"


@pytest.mark.asyncio
async def test_inactive_rudix_user_is_rejected(db_session: AsyncSession) -> None:
    svc = BotAskService(rate_limiter=_Limiter())  # type: ignore[arg-type]
    await _seed(db_session, user_active=False)
    out = await svc.handle_ask_event(db_session, event=_event())
    assert out.error is not None and out.error.code == "bot_user_not_authorized"
    assert "bots.ask.rejected_inactive_user" in await _actions(db_session)


@pytest.mark.asyncio
async def test_rate_limit_outcomes(db_session: AsyncSession) -> None:
    await _seed(db_session)
    limited = BotAskService(
        rate_limiter=_Limiter(BotRateLimitExceededError(7))  # type: ignore[arg-type]
    )
    out = await limited.handle_ask_event(db_session, event=_event())
    assert out.error is not None and out.error.code == "rate_limit_exceeded"
    assert "7 seconds" in out.text
    unavailable = BotAskService(
        rate_limiter=_Limiter(BotRateLimitUnavailableError())  # type: ignore[arg-type]
    )
    out = await unavailable.handle_ask_event(db_session, event=_event())
    assert out.error is not None and out.error.code == "rate_limiter_unavailable"
    actions = await _actions(db_session)
    assert "bots.ask.rejected_rate_limited" in actions and "bots.ask.failed" in actions


@pytest.mark.asyncio
async def test_query_failures_return_safe_messages(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _seed(db_session)
    svc = BotAskService(rate_limiter=_Limiter())  # type: ignore[arg-type]
    cases: list[tuple[Exception, str, str | None]] = [
        (HTTPException(403, detail="internal-sql-detail"), "permission_denied", "permission"),
        (HTTPException(404, detail="x"), "not_found", "not found or is not accessible"),
        (HTTPException(429, detail="x"), "rate_limit_exceeded", "could not answer"),
        (HTTPException(500, detail="x"), "bot_query_failed", "could not answer"),
        (
            HTTPException(400, detail={"code": "custom_code", "message": "Custom safe text"}),
            "custom_code",
            "Custom safe text",
        ),
        (RuntimeError("secret stack detail"), "bot_query_failed", "could not answer"),
    ]
    for error, code, fragment in cases:

        async def boom(*a: Any, _e: Exception = error, **k: Any) -> None:
            raise _e

        monkeypatch.setattr(mod, "run_internal_query", boom)
        out = await svc.handle_ask_event(db_session, event=_event(), request_id="req-1")
        assert out.ok is False and out.error is not None
        assert out.error.code == code
        assert fragment is not None and fragment in out.text
        assert "secret" not in out.text and "internal-sql-detail" not in out.text
    actions = await _actions(db_session)
    assert actions.count("bots.ask.requested") == len(cases)
    assert actions.count("bots.ask.failed") == len(cases)


@pytest.mark.asyncio
async def test_successful_query_uses_installation_default_scope(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, user, _ = await _seed(db_session, scope={"mode": "collections", "collection_ids": []})
    seen: dict[str, Any] = {}

    async def fake_query(principal: Any, payload: Any, session: Any, request_id: Any) -> Any:
        seen["principal"] = principal
        seen["payload"] = payload
        return SimpleNamespace(
            chat_session_id="s1", message_id="m1", not_found=False, citations=[], answer="42"
        )

    monkeypatch.setattr(mod, "run_internal_query", fake_query)
    rendered: dict[str, Any] = {}

    class _Renderer:
        def answer_response(self, **kwargs: Any) -> str:
            rendered.update(kwargs)
            return "rendered"

    svc = BotAskService(rate_limiter=_Limiter(), renderer=_Renderer())  # type: ignore[arg-type]
    out = await svc.handle_ask_event(db_session, event=_event(document_ids=("d1",)))
    assert out == "rendered"
    assert seen["principal"].user_id == str(user.id)
    assert seen["principal"].auth_provider == "slack_bot"
    assert seen["principal"].roles == [OrganizationRole.member.value]
    assert seen["payload"].source_scope.mode == "collections"
    assert seen["payload"].document_ids == ["d1"]
    assert "bots.ask.completed" in await _actions(db_session)

    # explicit event scope wins over installation default
    explicit = SourceScopeRequest(mode="all")
    await svc.handle_ask_event(db_session, event=_event(source_scope=explicit))
    assert seen["payload"].source_scope.mode == "all"


@pytest.mark.asyncio
async def test_default_scope_and_error_helpers(db_session: AsyncSession) -> None:
    # Without a channel mapping the installation default applies only when the ask names none.
    kw: dict[str, Any] = {
        "organization_id": uuid4(),
        "config_raw": {},
        "channel_id": "C1",
        "requested_document_ids": [],
    }
    unscoped = await resolve_bot_scope(db_session, default_scope_raw={}, requested_scope=None, **kw)
    assert unscoped.source_scope is None and unscoped.scope_mode == "all"
    assert unscoped.channel_mapped is False
    default = await resolve_bot_scope(
        db_session, default_scope_raw={"mode": "all"}, requested_scope=None, **kw
    )
    assert default.source_scope is not None and default.source_scope.mode == "all"
    explicit = SourceScopeRequest(mode="collections", collection_ids=["c1"])
    chosen = await resolve_bot_scope(
        db_session, default_scope_raw={"mode": "all"}, requested_scope=explicit, **kw
    )
    assert chosen.source_scope is explicit and chosen.scope_mode == "collection"

    assert BotAskService._http_error_code(HTTPException(400, detail={"code": " "})) == (
        "bot_query_failed"
    )
    assert BotAskService._http_error_code(HTTPException(400, detail={"code": "x"})) == "x"
    assert BotAskService._http_error_code(HTTPException(403)) == "permission_denied"
    assert BotAskService._http_error_code(HTTPException(404)) == "not_found"
    assert BotAskService._http_error_code(HTTPException(429)) == "rate_limit_exceeded"
    assert BotAskService._safe_http_error_message(
        HTTPException(403, detail={"message": ""})
    ).startswith("You do not have permission")
    assert BotAskService._safe_http_error_message(HTTPException(404)).startswith(
        "The requested Rudix source"
    )
    assert BotAskService._safe_http_error_message(HTTPException(500, detail="trace")) == (
        "Rudix could not answer this request right now."
    )


# ------------------------------------------------------------------ rate limiter


@pytest.mark.asyncio
async def test_rate_limiter_modes(monkeypatch: pytest.MonkeyPatch) -> None:
    svc = BotRateLimitService()
    kw: dict[str, Any] = {
        "provider": "slack",
        "external_workspace_id": "T",
        "external_user_id": "U",
    }
    monkeypatch.setattr(settings, "rate_limit_enabled", False)
    await svc.consume(**kw)  # inactive: no-op

    monkeypatch.setattr(settings, "rate_limit_enabled", True)
    monkeypatch.setattr(settings, "rate_limit_disable_in_test", False)
    monkeypatch.setattr(settings, "rate_limit_disable_in_development", False)
    monkeypatch.setattr(rl.redis_module, "redis_client", None)
    monkeypatch.setattr(settings, "rate_limit_redis_failure_mode", RateLimitRedisFailureMode.open)
    await svc.consume(**kw)  # fail-open without redis
    monkeypatch.setattr(settings, "rate_limit_redis_failure_mode", RateLimitRedisFailureMode.closed)
    with pytest.raises(BotRateLimitUnavailableError):
        await svc.consume(**kw)

    monkeypatch.setattr(rl.redis_module, "redis_client", object())

    async def blocked(*a: Any, **k: Any) -> Any:
        return SimpleNamespace(allowed=False, retry_after_seconds=9)

    monkeypatch.setattr(rl.sliding_window, "check", blocked)
    with pytest.raises(BotRateLimitExceededError) as exc:
        await svc.consume(**kw)
    assert exc.value.retry_after_seconds == 9

    async def allowed(*a: Any, **k: Any) -> Any:
        return SimpleNamespace(allowed=True, retry_after_seconds=0)

    monkeypatch.setattr(rl.sliding_window, "check", allowed)
    await svc.consume(**kw)

    async def broken(*a: Any, **k: Any) -> Any:
        raise ConnectionError("redis down")

    monkeypatch.setattr(rl.sliding_window, "check", broken)
    with pytest.raises(BotRateLimitUnavailableError):
        await svc.consume(**kw)
    monkeypatch.setattr(settings, "rate_limit_redis_failure_mode", RateLimitRedisFailureMode.open)
    await svc.consume(**kw)  # degraded: allowed
