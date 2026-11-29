"""HTTP coverage for /admin/ai-response-policy (CRUD, overrides, preview, logs)."""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest

from app.domains.ai_response_policy.repositories.ai_response_policy import (
    AiResponsePolicyRepository,
)

pytest_plugins = ["tests.cov_http_helpers"]

BASE = "/api/v1/admin/ai-response-policy"


async def _create(client, headers, name="Policy", **extra):
    resp = await client.post(BASE, json={"policy_name": name, **extra}, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()


@pytest.mark.asyncio
async def test_list_get_update_and_not_found(client, admin_h, other_h):
    first = await _create(client, admin_h, "One", blocked_topics=["gambling"])
    await _create(client, admin_h, "Two")
    pid = first["policy_id"]

    listing = await client.get(BASE, headers=admin_h, params={"limit": 1})
    assert listing.status_code == 200
    assert listing.json()["total"] == 2
    assert len(listing.json()["items"]) == 1

    got = await client.get(f"{BASE}/{pid}", headers=admin_h)
    assert got.status_code == 200
    assert got.json()["blocked_topics"] == ["gambling"]

    upd = await client.patch(
        f"{BASE}/{pid}",
        json={"policy_name": "Renamed", "min_confidence_threshold": 0.4, "is_active": True},
        headers=admin_h,
    )
    assert upd.status_code == 200, upd.text
    assert upd.json()["policy_name"] == "Renamed"
    assert upd.json()["is_active"] is True
    assert upd.json()["min_confidence_threshold"] == pytest.approx(0.4)

    off = await client.patch(f"{BASE}/{pid}", json={"is_active": False}, headers=admin_h)
    assert off.json()["is_active"] is False

    ghost = uuid4()
    for method, path, body in [
        ("get", f"{BASE}/{ghost}", None),
        ("patch", f"{BASE}/{ghost}", {"policy_name": "x"}),
        ("delete", f"{BASE}/{ghost}", None),
        ("post", f"{BASE}/{ghost}/activate", None),
        ("post", f"{BASE}/{ghost}/deactivate", None),
        ("put", f"{BASE}/{ghost}/collections/{uuid4()}", {}),
        ("delete", f"{BASE}/{ghost}/collections/{uuid4()}", None),
        ("get", f"{BASE}/not-a-uuid", None),
    ]:
        kwargs = {"headers": admin_h}
        if body is not None:
            kwargs["json"] = body
        r = await getattr(client, method)(path, **kwargs)
        assert r.status_code == 404, (method, path, r.text)
        assert (
            r.json()["detail"] == "AI response policy not found"
            or "not found" in r.json()["detail"]
        )

    # another organization sees nothing and cannot change the policy
    assert (await client.get(f"{BASE}/{pid}", headers=other_h)).status_code == 404
    assert (await client.get(BASE, headers=other_h)).json()["total"] == 0
    patch = await client.patch(f"{BASE}/{pid}", json={"policy_name": "hack"}, headers=other_h)
    assert patch.status_code == 404


@pytest.mark.asyncio
async def test_activation_is_exclusive_and_active_endpoint(client, admin_h):
    a = await _create(client, admin_h, "A")
    b = await _create(client, admin_h, "B")

    none = await client.get(f"{BASE}/active", headers=admin_h)
    assert none.status_code == 200 and none.json() is None

    assert (await client.post(f"{BASE}/{a['policy_id']}/activate", headers=admin_h)).json()[
        "is_active"
    ]
    assert (await client.post(f"{BASE}/{b['policy_id']}/activate", headers=admin_h)).json()[
        "is_active"
    ]
    active = await client.get(f"{BASE}/active", headers=admin_h)
    assert active.json()["policy_id"] == b["policy_id"]
    a_now = await client.get(f"{BASE}/{a['policy_id']}", headers=admin_h)
    assert a_now.json()["is_active"] is False

    # active policies cannot be deleted until deactivated
    blocked = await client.delete(f"{BASE}/{b['policy_id']}", headers=admin_h)
    assert blocked.status_code == 409
    assert blocked.json()["detail"] == "Deactivate the policy before deleting it."
    deact = await client.post(f"{BASE}/{b['policy_id']}/deactivate", headers=admin_h)
    assert deact.json()["is_active"] is False
    assert (await client.delete(f"{BASE}/{b['policy_id']}", headers=admin_h)).status_code == 204


@pytest.mark.asyncio
async def test_collection_override_lifecycle(client, admin_h, member_h):
    policy = await _create(client, admin_h, "With override")
    pid = policy["policy_id"]
    cid = str(uuid4())

    put = await client.put(
        f"{BASE}/{pid}/collections/{cid}",
        json={"citation_mode": "required", "blocked_topics": ["x"], "min_sources_required": 2},
        headers=admin_h,
    )
    assert put.status_code == 200, put.text
    body = put.json()
    assert body["collection_id"] == cid
    assert body["org_policy_id"] == pid
    assert body["citation_mode"] == "required"
    assert body["blocked_topics"] == ["x"]
    assert body["min_sources_required"] == 2

    again = await client.put(
        f"{BASE}/{pid}/collections/{cid}", json={"refusal_message": "no"}, headers=admin_h
    )
    assert again.status_code == 200
    assert again.json()["override_id"] == body["override_id"]
    assert again.json()["refusal_message"] == "no"

    assert (
        await client.put(f"{BASE}/{pid}/collections/{cid}", json={}, headers=member_h)
    ).status_code == 403

    assert (
        await client.delete(f"{BASE}/{pid}/collections/{cid}", headers=admin_h)
    ).status_code == 204
    gone = await client.delete(f"{BASE}/{pid}/collections/{cid}", headers=admin_h)
    assert gone.status_code == 404
    assert gone.json()["detail"] == "Collection override not found"


@pytest.mark.asyncio
async def test_preview_variants_and_logs(client, admin_h, other_h, db, org):
    strict = await _create(
        client,
        admin_h,
        "Strict",
        citation_mode="required",
        min_confidence_threshold=0.6,
        no_answer_behavior="refuse",
        refusal_message="Not allowed.",
        disclaimer_text="Check sources.",
    )
    pid = strict["policy_id"]

    # no active policy -> default source, allowed
    default = await client.post(
        f"{BASE}/preview", json={"question": "hello", "citation_count": 1}, headers=admin_h
    )
    assert default.status_code == 200
    assert default.json()["outcome"] == "allowed"
    assert default.json()["policy_id"] is None

    # citation required but none supplied -> blocked, custom refusal surfaced
    blocked = await client.post(
        f"{BASE}/preview",
        json={"question": "hello", "policy_id": pid, "citation_count": 0},
        headers=admin_h,
    )
    assert blocked.status_code == 200, blocked.text
    assert blocked.json()["outcome"] == "blocked"
    assert blocked.json()["refusal_message"] == "Not allowed."
    assert blocked.json()["policy_id"] == pid
    assert blocked.json()["violated_rules"]

    # collection override is applied in the preview
    cid = str(uuid4())
    await client.put(
        f"{BASE}/{pid}/collections/{cid}",
        json={"citation_mode": "optional", "min_confidence_threshold": 0.0},
        headers=admin_h,
    )
    allowed = await client.post(
        f"{BASE}/preview",
        json={
            "question": "hello",
            "policy_id": pid,
            "collection_id": cid,
            "citation_count": 0,
            "confidence_score": 0.9,
        },
        headers=admin_h,
    )
    assert allowed.status_code == 200
    assert allowed.json()["policy_source"] != "default"

    missing = await client.post(
        f"{BASE}/preview", json={"question": "q", "policy_id": str(uuid4())}, headers=admin_h
    )
    assert missing.status_code == 404

    # preview runs are recorded as previews and kept out of the live evaluation log
    logs = await client.get(f"{BASE}/logs", headers=admin_h)
    assert logs.status_code == 200
    assert logs.json()["total"] == 0

    live = AiResponsePolicyRepository()
    for outcome in ("blocked", "allowed", "blocked"):
        await live.create_eval_log(
            db,
            organization_id=org.id,
            user_id=None,
            org_policy_id=UUID(pid),
            collection_id=None,
            chat_session_id=None,
            chat_message_id=None,
            outcome=outcome,
            policy_source="org",
            violated_rules=["citation_required"] if outcome == "blocked" else [],
            warning_flags=[],
            question_preview="hello",
            confidence_score=0.5,
            citation_count=0,
            stale_source_count=0,
            is_preview_run=False,
        )
    await db.commit()
    all_logs = await client.get(f"{BASE}/logs", headers=admin_h)
    assert all_logs.json()["total"] == 3
    only_blocked = await client.get(f"{BASE}/logs", headers=admin_h, params={"outcome": "blocked"})
    assert only_blocked.json()["total"] == 2
    assert {i["outcome"] for i in only_blocked.json()["items"]} == {"blocked"}
    assert only_blocked.json()["items"][0]["violated_rules"] == ["citation_required"]
    assert only_blocked.json()["items"][0]["org_policy_id"] == pid

    # another organization neither sees these logs nor can preview this policy
    foreign = await client.post(
        f"{BASE}/preview", json={"question": "q", "policy_id": pid}, headers=other_h
    )
    assert foreign.status_code == 404
    assert (await client.get(f"{BASE}/logs", headers=other_h)).json()["total"] == 0


@pytest.mark.asyncio
async def test_member_forbidden_on_all_admin_routes(client, member_h):
    for method, path in [
        ("get", BASE),
        ("get", f"{BASE}/active"),
        ("get", f"{BASE}/logs"),
        ("post", f"{BASE}/preview"),
    ]:
        kwargs = {"headers": member_h}
        if method == "post":
            kwargs["json"] = {"question": "q"}
        assert (await getattr(client, method)(path, **kwargs)).status_code == 403, path


@pytest.mark.xfail(
    strict=True,
    reason="admin_ai_response_policy.py:572 preview_policy sets policy.is_active = True on the "
    "managed ORM row; the commit at :624 persists it, so previewing a draft policy activates "
    "it for the organization",
)
@pytest.mark.asyncio
async def test_preview_of_draft_policy_does_not_activate_it(client, admin_h):
    draft = await _create(client, admin_h, "Draft", citation_mode="required")
    pid = draft["policy_id"]
    preview = await client.post(
        f"{BASE}/preview", json={"question": "hi", "policy_id": pid}, headers=admin_h
    )
    assert preview.status_code == 200
    after = await client.get(f"{BASE}/{pid}", headers=admin_h)
    assert after.json()["is_active"] is False
    assert (await client.get(f"{BASE}/active", headers=admin_h)).json() is None
