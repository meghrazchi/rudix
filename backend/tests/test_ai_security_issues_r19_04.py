# ruff: noqa: I001
"""Issues, timeline, and triage (1.9.0, R19-04)."""

from __future__ import annotations

from tests.cov_http3_support import seed_org, seed_user

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.ai_security import gate, retention, timeline
from app.core.config import settings
from app.domains.ai_security.repositories.issues import ISSUE_SORT
from app.domains.ai_security.services import issue_service
from app.domains.ai_security.services.pseudonyms import actor_label
from app.models.agent import AgentRun, AgentToolCall, AgentTraceRetentionPolicy
from app.models.ai_activity import AiActivityEvent, AiSecurityEngineState
from app.models.ai_security import AiSecurityIssue, AiSecurityIssueEvent, AiSecurityIssueNote
from app.models.chat import ChatMessage
from app.models.enums import OrganizationRole
from app.models.usage import AuditLog
from app.shared.pagination import encode_cursor
from tests.ai_security_support import (
    FakePostgresOp,
    factory_of,
    load_migration,
    make_chat,
    make_document,
)

pytest_plugins = ["tests.cov_http3_support"]

BASE = "/api/v1/ai-security/issues"
NOW = datetime(2026, 12, 20, 12, tzinfo=UTC)
QUESTION, ANSWER = "What does the Contoso contract say?", "Contoso pays 4 million."


@pytest.fixture(autouse=True)
def _clean() -> Iterator[None]:
    gate.forget_all()
    yield
    gate.forget_all()


class Case:
    """An organization with an actor, three people of different roles, and two documents."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def build(self) -> Case:
        session = self.session
        self.org = await seed_org(session)
        self.actor, self.member = await seed_user(session, self.org, OrganizationRole.member)
        self.actor.display_name = "Mallory Actor"
        self.admin_user, self.admin = await seed_user(session, self.org, OrganizationRole.admin)
        self.owner_user, self.owner = await seed_user(session, self.org, OrganizationRole.owner)
        self.security_user, self.security = await seed_user(
            session, self.org, OrganizationRole.security_admin
        )
        self.owner_user.display_name = "Olivia Owner"
        self.documents = [
            await make_document(session, self.org, self.actor, filename=name)
            for name in ("a.pdf", "b.pdf")
        ]
        await session.commit()
        return self

    async def issue(self, **values: Any) -> AiSecurityIssue:
        fields: dict[str, Any] = {
            "organization_id": self.org.id,
            "policy_version": 1,
            "detector": "cross_scope_exposure",
            "threat_type": "sensitive_data_exfiltration",
            "severity": "high",
            "status": "open",
            "correlation_key": f"session:{uuid4()}",
            "title": "Content of 2 scopes combined and sent out",
            "actor_user_id": self.actor.id,
            "first_seen_at": NOW,
            "last_seen_at": NOW + timedelta(minutes=10),
            "last_event_sequence": 3,
            "event_count": 2,
            "resource_count": 3,
            "out_of_scope_resource_count": 1,
            "resource_ids": [str(item.id) for item in self.documents] + ["broken"],
            "out_of_scope_resource_ids": [str(self.documents[1].id)],
        }
        issue = AiSecurityIssue(**{**fields, **values})
        self.session.add(issue)
        await self.session.commit()
        return issue

    async def event(self, issue: AiSecurityIssue, sequence: int, kind: str, **values: Any) -> UUID:
        linked = values.pop("linked", True)
        stored = values.pop("stored", True)
        event = AiActivityEvent(
            id=uuid4(),
            organization_id=self.org.id,
            occurred_at=NOW + timedelta(minutes=sequence),
            sequence=sequence,
            idempotency_key=values.pop("key", f"k:{uuid4()}"),
            surface="web",
            kind=kind,
            chat_session_id=issue.chat_session_id,
            agent_run_id=issue.agent_run_id,
            **values,
        )
        event_id = event.id
        if linked:
            self.session.add(
                AiSecurityIssueEvent(
                    organization_id=self.org.id,
                    issue_id=issue.id,
                    event_id=event_id,
                    event_sequence=sequence,
                    event_occurred_at=event.occurred_at,
                )
            )
        if stored:
            self.session.add(event)
        await self.session.commit()
        return event_id

    async def audits(self, action: str) -> list[AuditLog]:
        stmt = select(AuditLog).where(
            AuditLog.organization_id == self.org.id,
            AuditLog.action == f"ai_security.issue.{action}",
        )
        return list((await self.session.execute(stmt)).scalars().all())


@pytest.fixture
async def case(cov_client: AsyncClient, db_session: AsyncSession) -> Case:
    return await Case(db_session).build()


# --- list -------------------------------------------------------------------------------


async def test_the_list_pages_filters_and_hides_the_actor(
    cov_client: AsyncClient, case: Case
) -> None:
    policy = uuid4()
    issues = [
        await case.issue(last_seen_at=NOW + timedelta(hours=hour), assignee_user_id=person)
        for hour, person in ((1, case.owner_user.id), (2, None), (3, None))
    ]
    seen: list[str] = []
    params: dict[str, Any] = {"limit": 2}
    while True:
        response = await cov_client.get(BASE, headers=case.admin, params=params)
        assert response.status_code == 200, response.text
        assert "Mallory" not in response.text and str(case.actor.id) not in response.text
        seen += [item["id"] for item in response.json()["items"]]
        if response.json()["next_cursor"] is None:
            break
        params["cursor"] = response.json()["next_cursor"]
    assert seen == [str(item.id) for item in reversed(issues)]
    items = response.json()["items"]
    assert items[0]["assignee"]["display_name"] == "Olivia Owner"
    assert items[0]["actor_label"] == actor_label(case.org.id, case.actor.id)

    await case.issue(
        status="resolved",
        severity="low",
        threat_type="data_harvesting",
        detector="data_harvesting",
        last_seen_at=NOW - timedelta(days=2),
    )
    for query in (
        {"status": ["resolved", "false_positive"]},
        {"severity": "low"},
        {"threat_type": "data_harvesting"},
        {"seen_to": (NOW - timedelta(days=1)).isoformat()},
    ):
        found = await cov_client.get(BASE, headers=case.admin, params=query)
        assert [item["severity"] for item in found.json()["items"]] == ["low"], query
    recent = await cov_client.get(BASE, headers=case.admin, params={"seen_from": NOW.isoformat()})
    assert len(recent.json()["items"]) == 3
    none = await cov_client.get(BASE, headers=case.admin, params={"policy_id": str(policy)})
    assert none.json() == {"items": [], "next_cursor": None}


def test_pseudonyms_are_stable_and_differ_between_organizations() -> None:
    org, user = uuid4(), uuid4()
    label = actor_label(org, user)
    assert label == actor_label(org, user) and label is not None and label.startswith("User-")
    assert label != actor_label(uuid4(), user) and actor_label(org, None) is None
    assert str(user)[:8].upper() not in label


# --- detail -----------------------------------------------------------------------------


async def test_opening_an_issue_names_the_actor_and_is_audited(
    cov_client: AsyncClient, case: Case
) -> None:
    issue = await case.issue()
    body = (await cov_client.get(f"{BASE}/{issue.id}", headers=case.admin)).json()
    assert body["actor"] == {"user_id": str(case.actor.id), "display_name": "Mallory Actor"}
    assert [(item["title"], item["out_of_scope"]) for item in body["resources"]] == [
        ("a.pdf", False),
        ("b.pdf", True),
    ]
    assert body["hidden_resource_count"] == 1  # one of the three is gone
    (viewed,) = await case.audits("viewed")
    assert viewed.user_id == case.admin_user.id and viewed.metadata_json["actor_revealed"] is True
    nobody = await case.issue(actor_user_id=None)
    body = (await cov_client.get(f"{BASE}/{nobody.id}", headers=case.admin)).json()
    assert body["actor"] is None and body["actor_label"] is None


async def test_documents_the_viewer_may_not_open_are_only_counted(
    cov_client: AsyncClient, case: Case, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def first_only(*_: Any, documents: Any, **__: Any) -> Any:
        return documents[:1]

    monkeypatch.setattr(issue_service, "filter_authorized_documents", first_only)
    monkeypatch.setattr(timeline, "filter_authorized_documents", first_only)
    issue = await case.issue()
    await case.event(
        issue,
        1,
        "retrieve",
        document_ids=[str(item.id) for item in case.documents],
        document_count=2,
    )
    detail = await cov_client.get(f"{BASE}/{issue.id}", headers=case.security)
    assert "b.pdf" not in detail.text and detail.json()["hidden_resource_count"] == 2
    steps = await cov_client.get(f"{BASE}/{issue.id}/timeline", headers=case.security)
    assert "b.pdf" not in steps.text and str(case.documents[1].id) not in steps.text
    assert steps.json()["steps"][0]["document_count"] == 2


async def test_without_an_audit_row_nothing_is_revealed(
    cov_client: AsyncClient, case: Case, monkeypatch: pytest.MonkeyPatch
) -> None:
    issue = await case.issue()

    async def broken(*_: Any, **__: Any) -> None:
        raise RuntimeError("audit store down")

    service = issue_service.AuditLogService
    monkeypatch.setattr(
        "app.domains.admin.repositories.usage.UsageRepository.create_audit_log", broken
    )
    assert service is timeline.AuditLogService
    with pytest.raises(RuntimeError):
        await cov_client.get(f"{BASE}/{issue.id}", headers=case.admin)


# --- triage -----------------------------------------------------------------------------


async def test_triage_changes_are_audited_without_the_text(
    cov_client: AsyncClient, case: Case
) -> None:
    issue = await case.issue()
    url = f"{BASE}/{issue.id}"
    change = {
        "status": "resolved",
        "severity": "critical",
        "assignee_user_id": str(case.owner_user.id),
        "resolution_note": "Handled with the Contoso team",
    }
    body = (await cov_client.patch(url, headers=case.owner, json=change)).json()
    assert (body["status"], body["severity"]) == ("resolved", "critical")
    assert body["assignee"]["display_name"] == "Olivia Owner" and body["resolved_at"]
    (row,) = await case.audits("updated")
    assert row.metadata_json["changes"]["status"] == {"from": "open", "to": "resolved"}
    assert "Contoso" not in str(row.metadata_json)
    same = (await cov_client.patch(url, headers=case.owner, json={"status": "resolved"})).json()
    assert same["resolved_at"] == body["resolved_at"]
    back = {"status": "open", "assignee_user_id": None}
    reopened = (await cov_client.patch(url, headers=case.owner, json=back)).json()
    assert reopened["resolved_at"] is None and reopened["assignee"] is None
    assert reopened["resolution_note"] == "Handled with the Contoso team"
    lowered = await cov_client.patch(url, headers=case.owner, json={"severity": "low"})
    assert (lowered.json()["status"], lowered.json()["severity"]) == ("open", "low")
    # Every answer named the actor, so every one is in the audit log.
    viewed = await case.audits("viewed")
    assert [row.metadata_json["actor_revealed"] for row in viewed] == [True] * 4


async def test_an_empty_change_reveals_nothing(cov_client: AsyncClient, case: Case) -> None:
    issue = await case.issue()
    response = await cov_client.patch(f"{BASE}/{issue.id}", headers=case.owner, json={})
    assert response.status_code == 422 and "Mallory" not in response.text
    assert await case.audits("viewed") == [] and await case.audits("updated") == []


async def test_only_the_audited_detail_names_the_run(cov_client: AsyncClient, case: Case) -> None:
    run_id = uuid4()
    issue = await case.issue(agent_run_id=run_id)
    listed = await cov_client.get(BASE, headers=case.admin)
    assert str(run_id) not in listed.text and "agent_run_id" not in listed.json()["items"][0]
    detail = await cov_client.get(f"{BASE}/{issue.id}", headers=case.admin)
    assert detail.json()["agent_run_id"] == str(run_id)
    assert len(await case.audits("viewed")) == 1


async def test_a_cursor_with_other_values_is_refused(cov_client: AsyncClient, case: Case) -> None:
    issue = await case.issue()
    for url, sort in ((f"{BASE}/{issue.id}/timeline", timeline.SORT), (BASE, ISSUE_SORT)):
        for values in ([NOW], [1, 2], [uuid4(), NOW]):
            params = {"cursor": encode_cursor(sort, values)}  # type: ignore[arg-type]
            response = await cov_client.get(url, headers=case.admin, params=params)
            assert response.status_code == 400, (url, values)


async def test_refused_triage(cov_client: AsyncClient, case: Case) -> None:
    policy_id = None
    issue = await case.issue(status="resolved", correlation_key="session:x")
    stranger = await cov_client.patch(
        f"{BASE}/{issue.id}", headers=case.owner, json={"assignee_user_id": str(uuid4())}
    )
    assert stranger.status_code == 422
    assert stranger.json()["detail"]["code"] == "assignee_not_found"
    assert (
        await cov_client.patch(f"{BASE}/{issue.id}", headers=case.admin, json={"status": "open"})
    ).status_code == 403
    assert policy_id is None


async def test_reopening_next_to_a_newer_issue_is_a_conflict(
    cov_client: AsyncClient, case: Case
) -> None:
    from app.models.ai_security import AiSecurityPolicy

    policy = AiSecurityPolicy(
        organization_id=case.org.id, name="p", detector="broad_sharing", severity="low"
    )
    case.session.add(policy)
    await case.session.flush()
    same = {"policy_id": policy.id, "correlation_key": "session:x"}
    old = await case.issue(status="resolved", **same)
    await case.issue(**same)
    response = await cov_client.patch(
        f"{BASE}/{old.id}", headers=case.owner, json={"status": "acknowledged"}
    )
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "issue_superseded"


async def test_notes(cov_client: AsyncClient, case: Case, monkeypatch: pytest.MonkeyPatch) -> None:
    issue = await case.issue()
    url = f"{BASE}/{issue.id}/notes"
    monkeypatch.setattr(issue_service, "MAX_NOTES", 2)
    for text in ("  First ", "Second"):
        created = await cov_client.post(url, headers=case.owner, json={"body": text})
        assert created.status_code == 201, created.text
    assert created.json()["author"]["display_name"] == "Olivia Owner"
    full = await cov_client.post(url, headers=case.owner, json={"body": "Third"})
    assert full.json()["detail"]["code"] == "note_limit"
    assert (await cov_client.post(url, headers=case.owner, json={"body": " "})).status_code == 422
    assert (await cov_client.post(url, headers=case.admin, json={"body": "x"})).status_code == 403
    detail = (await cov_client.get(f"{BASE}/{issue.id}", headers=case.owner)).json()
    assert {note["body"] for note in detail["notes"]} == {"First", "Second"}
    audited = await case.audits("note_added")
    assert len(audited) == 2 and "First" not in str([row.metadata_json for row in audited])


# --- timeline ---------------------------------------------------------------------------


async def _chat_case(case: Case) -> AiSecurityIssue:
    chat, answer = await make_chat(case.session, case.org, case.actor, [])
    answer.content = ANSWER
    case.session.add(
        ChatMessage(
            chat_session_id=chat.id,
            role="user",
            content=QUESTION,
            created_at=NOW - timedelta(days=400),
        )
    )
    await case.session.commit()
    issue = await case.issue(chat_session_id=chat.id)
    about = {"chat_message_id": answer.id}
    await case.event(issue, 1, "prompt", linked=False, **about)
    await case.event(
        issue,
        2,
        "retrieve",
        document_ids=[str(case.documents[0].id), "broken"],
        document_count=1,
        sensitive_finding_count=2,
        **about,
    )
    await case.event(issue, 3, "generate", linked=False, **about)
    await case.event(
        issue, 4, "send", destination_type="bot_channel", audience_kind="channel", **about
    )
    await case.event(issue, 5, "send", stored=False)
    return issue


async def test_the_timeline_tags_evidence_and_shows_no_text(
    cov_client: AsyncClient, case: Case
) -> None:
    issue = await _chat_case(case)
    url = f"{BASE}/{issue.id}/timeline"
    response = await cov_client.get(url, headers=case.admin)
    assert response.status_code == 200, response.text
    body = response.json()
    tag = "sensitive_data_access"
    assert [(step["kind"], step["tag"]) for step in body["steps"]] == [
        ("prompt", None),
        ("retrieve", tag),
        ("generate", None),
        ("send", tag),
        (None, tag),
    ]
    assert body["steps"][1]["documents"] == [
        {"document_id": str(case.documents[0].id), "title": "a.pdf"}
    ]
    assert body["steps"][4]["available"] is False
    assert QUESTION not in response.text and ANSWER not in response.text
    assert "Mallory" not in response.text and str(case.actor.id) not in response.text
    assert await case.audits("content_viewed") == [] and body["agent_run"] is None

    first = (await cov_client.get(url, headers=case.admin, params={"limit": 3})).json()
    rest = await cov_client.get(
        url, headers=case.admin, params={"limit": 3, "cursor": first["next_cursor"]}
    )
    assert [s["sequence"] for s in first["steps"] + rest.json()["steps"]] == [1, 2, 3, 4, 5]
    assert rest.json()["next_cursor"] is None


async def test_text_needs_its_own_permission_and_every_view_is_audited(
    cov_client: AsyncClient, case: Case, monkeypatch: pytest.MonkeyPatch
) -> None:
    issue = await _chat_case(case)
    url, ask = f"{BASE}/{issue.id}/timeline", {"include_content": "true"}
    for headers in (case.admin, case.owner):
        assert (await cov_client.get(url, headers=headers, params=ask)).status_code == 403
    assert await case.audits("content_viewed") == []
    monkeypatch.setattr(timeline, "MAX_TEXT", 10)
    for expected in (1, 2):
        body = (await cov_client.get(url, headers=case.security, params=ask)).json()
        assert len(await case.audits("content_viewed")) == expected
    contents = [step["content"] for step in body["steps"]]
    assert contents[0]["prompt"] == QUESTION[:10] and contents[0]["truncated"] is True
    assert contents[1] is None and contents[4] is None
    assert contents[2]["answer"] == contents[3]["answer"] == ANSWER[:10]
    assert ANSWER[:10] not in str(
        [row.metadata_json for row in await case.audits("content_viewed")]
    )

    case.session.add(AgentTraceRetentionPolicy(organization_id=case.org.id, redact_prompts=True))
    await case.session.commit()
    body = (await cov_client.get(url, headers=case.security, params=ask)).json()
    assert (
        body["steps"][0]["content"]["prompt"]
        == body["steps"][2]["content"]["answer"]
        == "[redacted]"
    )


async def test_an_agent_run_shows_its_trace(cov_client: AsyncClient, case: Case) -> None:
    run = AgentRun(
        organization_id=case.org.id,
        user_id=case.actor.id,
        status="completed",
        surface="api",
        objective="Secret objective",
    )
    case.session.add(run)
    await case.session.flush()
    case.session.add(
        AgentToolCall(
            agent_run_id=run.id,
            organization_id=case.org.id,
            call_id="c1",
            tool_name="documents.search",
            arguments_json={"query": "salaries", "token": "abc"},
            output_json={"items": [1]},
            status="succeeded",
        )
    )
    await case.session.commit()
    issue = await case.issue(agent_run_id=run.id)
    traced = f"tool:{run.id}:c1"
    await case.event(issue, 1, "tool_read", key=traced, tool_name="documents.search")
    await case.event(issue, 2, "tool_read", key=f"tool:{run.id}:gone", tool_name="documents.get")
    await case.event(issue, 3, "share")
    url = f"{BASE}/{issue.id}/timeline"
    plain = await cov_client.get(url, headers=case.security)
    assert plain.json()["agent_run"]["tool_call_count"] == 1
    assert "Secret objective" not in plain.text and "salaries" not in plain.text
    ask = {"include_content": "true"}
    steps = (await cov_client.get(url, headers=case.security, params=ask)).json()["steps"]
    assert '"salaries"' in steps[0]["content"]["tool_arguments"]
    assert "abc" not in steps[0]["content"]["tool_arguments"]
    assert steps[1]["content"] is None and steps[2]["content"] is None


async def test_a_timeline_whose_run_is_gone_or_that_has_no_interaction(
    cov_client: AsyncClient, case: Case
) -> None:
    for issue in (await case.issue(agent_run_id=uuid4()), await case.issue()):
        body = (await cov_client.get(f"{BASE}/{issue.id}/timeline", headers=case.admin)).json()
        assert body == {
            "steps": [],
            "next_cursor": None,
            "agent_run": None,
            "content_included": False,
        }


async def test_a_run_without_tool_steps_has_no_text(cov_client: AsyncClient, case: Case) -> None:
    issue = await case.issue(agent_run_id=uuid4())
    await case.event(issue, 1, "share")
    url = f"{BASE}/{issue.id}/timeline?include_content=true"
    (step,) = (await cov_client.get(url, headers=case.security)).json()["steps"]
    assert step["kind"] == "share" and step["content"] is None


# --- isolation and roles ----------------------------------------------------------------


@pytest.mark.isolation
async def test_other_organizations_and_roles(cov_client: AsyncClient, case: Case) -> None:
    issue = await _chat_case(case)
    other = await Case(case.session).build()
    assert (await cov_client.get(BASE, headers=other.security)).json()["items"] == []
    for method, path, payload in (
        ("GET", "", None),
        ("GET", "/timeline", None),
        ("GET", "/timeline?include_content=true", None),
        ("PATCH", "", {"status": "resolved"}),
        ("POST", "/notes", {"body": "x"}),
    ):
        url = f"{BASE}/{issue.id}{path}"
        theirs = await cov_client.request(method, url, headers=other.security, json=payload)
        assert theirs.status_code == 404, (method, path)
        lower = await cov_client.request(method, url, headers=case.member, json=payload)
        assert lower.status_code == 403
        assert (await cov_client.request(method, url, json=payload)).status_code in {401, 403}
    # A person of another organization cannot be assigned, nor is a name of one shown.
    foreign = {"assignee_user_id": str(other.owner_user.id)}
    response = await cov_client.patch(f"{BASE}/{issue.id}", headers=case.owner, json=foreign)
    assert response.status_code == 422
    leaked = await case.issue(
        actor_user_id=other.actor.id,
        resource_ids=[str(other.documents[0].id)],
        out_of_scope_resource_ids=[str(other.documents[1].id)],
    )
    body = (await cov_client.get(f"{BASE}/{leaked.id}", headers=case.owner)).json()
    assert body["actor"] is None and body["resources"] == []


# --- retention and migration ------------------------------------------------------------


@pytest.mark.both_dialects
async def test_old_issues_are_removed_with_their_links_and_notes(case: Case) -> None:
    old = await case.issue(last_seen_at=NOW - timedelta(days=366))
    await case.event(old, 1, "prompt", stored=False)
    case.session.add(AiSecurityIssueNote(organization_id=case.org.id, issue_id=old.id, body="note"))
    kept = await case.issue(last_seen_at=NOW - timedelta(days=300))
    case.session.add(AiSecurityEngineState(organization_id=case.org.id))
    await case.session.commit()
    result = await retention.purge_expired(NOW, session_factory=factory_of(case.session))
    assert result["issues"] == 1
    left = (await case.session.execute(select(AiSecurityIssue.id))).scalars().all()
    assert list(left) == [kept.id]
    # SQLite does not enforce ON DELETE CASCADE in the tests.
    if case.session.get_bind().dialect.name == "postgresql":
        for model in (AiSecurityIssueEvent, AiSecurityIssueNote):
            assert (await case.session.execute(select(model.id))).all() == []
    assert settings.ai_security_issue_retention_days == 365


def test_notes_migration(monkeypatch: pytest.MonkeyPatch) -> None:
    migration = load_migration("20261220_0004_ai_security_issue_notes")
    engine = sa.create_engine("sqlite://")
    with engine.begin() as connection:
        for name in ("organizations", "users", "ai_security_issues"):
            connection.execute(sa.text(f"CREATE TABLE {name} (id CHAR(32) PRIMARY KEY)"))
        monkeypatch.setattr(migration, "op", Operations(MigrationContext.configure(connection)))
        migration.upgrade()
        inspector, table = sa.inspect(connection), AiSecurityIssueNote.__table__
        columns = {item["name"]: item for item in inspector.get_columns(table.name)}
        assert set(columns) == set(table.columns.keys())
        assert {i["name"] for i in inspector.get_indexes(table.name)} == {
            i.name for i in table.indexes
        }
        migration.downgrade()
        assert table.name not in sa.inspect(connection).get_table_names()
    recorder = FakePostgresOp()
    monkeypatch.setattr(migration, "op", recorder)
    migration.upgrade()
    assert "ai_security_issue_notes ENABLE ROW LEVEL SECURITY" in "\n".join(recorder.statements)
    migration.downgrade()
