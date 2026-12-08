"""Approval workflow: routing, self-approval, reject, delegate, history, notifications."""
from __future__ import annotations

import pytest

from tests.conftest import journal_body
from tests.helpers import app_sql, err, make_user


async def _submit(client, h, ledger, amount, **kw) -> dict:
    j = (await client.post("/gl/journals", headers=h, json=journal_body(ledger, amount, **kw))).json()
    r = await client.post(f"/gl/journals/{j['id']}/submit", headers=h)
    assert r.status_code == 200, r.text
    return r.json()


async def _task_for(client, h, journal_id) -> dict | None:
    items = (await client.get("/wf/tasks/mine", headers=h, params={"limit": 500})).json()["items"]
    return next((t for t in items if t["entity_id"] == journal_id), None)


@pytest.mark.parametrize("amount,expected", [("9999.99", "APPROVED"), ("10000.00", "APPROVED"), ("10000.01", "PENDING_APPROVAL")])
async def test_threshold_routing(client, accountant, manager, ledger, amount, expected):
    j = await _submit(client, accountant, ledger, amount)
    assert j["status"] == expected
    task = await _task_for(client, manager, j["id"])
    if expected == "APPROVED":
        assert j["wf_instance_id"] is None and task is None
    else:
        assert j["wf_instance_id"] and task and task["assignee_role_code"] == "GL_MANAGER" and task["step_code"] == "GL_MGR"
        assert task["due_at"] is not None
        # the accountant does not hold GL_MANAGER -> no task in their inbox
        assert await _task_for(client, accountant, j["id"]) is None


async def test_full_approval_history(client, accountant, manager, ledger, seeded):
    j = await _submit(client, accountant, ledger, 25000)
    t = await _task_for(client, manager, j["id"])
    r = await client.post(f"/wf/tasks/{t['id']}/approve", headers=manager, json={"comments": "looks fine"})
    assert r.status_code == 200 and r.json()["status"] == "APPROVED"
    inst = (await client.get(f"/wf/instances/{j['wf_instance_id']}", headers=accountant)).json()
    assert [h["action"] for h in inst["history"]] == ["START", "APPROVE", "APPROVED"]
    appr = inst["history"][1]
    assert appr["actor_id"] == seeded["DEMO"]["users"]["gl.manager"] and appr["comments"] == "looks fine" and appr["task_id"] == t["id"]
    assert inst["tasks"][0]["status"] == "APPROVED" and inst["tasks"][0]["acted_by"] == seeded["DEMO"]["users"]["gl.manager"]
    assert (await client.get(f"/gl/journals/{j['id']}", headers=accountant)).json()["status"] == "APPROVED"
    # acting twice
    r = await client.post(f"/wf/tasks/{t['id']}/approve", headers=manager, json={})
    assert r.status_code == 409 and err(r) == "TASK_CLOSED"
    audit = (await client.get("/admin/audit", headers=await _login_admin(client), params={"entity_id": t["id"], "action": "APPROVE"})).json()
    assert audit["total"] == 1


async def _login_admin(client):
    r = await client.post("/auth/login", json={"tenant_code": "DEMO", "username": "admin", "password": "Admin#Test-Passw0rd"})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def test_self_approval_blocked_for_approve_reject_and_delegate(client, manager, ledger, seeded):
    j = await _submit(client, manager, ledger, 50000)
    t = await _task_for(client, manager, j["id"])
    for action, body in (("approve", {}), ("reject", {})):
        r = await client.post(f"/wf/tasks/{t['id']}/{action}", headers=manager, json=body)
        assert r.status_code == 403 and err(r) == "SELF_APPROVAL"
    r = await client.post(f"/wf/tasks/{t['id']}/delegate", headers=manager, json={"user_id": seeded["DEMO"]["users"]["admin"]})
    assert err(r) == "SELF_APPROVAL"
    assert (await client.get(f"/gl/journals/{j['id']}", headers=manager)).json()["status"] == "PENDING_APPROVAL"


async def test_cannot_delegate_to_creator(client, admin, accountant, manager, ledger, seeded):
    j = await _submit(client, accountant, ledger, 30000)
    t = await _task_for(client, manager, j["id"])
    r = await client.post(f"/wf/tasks/{t['id']}/delegate", headers=manager, json={"user_id": seeded["DEMO"]["users"]["gl.accountant"]})
    assert r.status_code == 422 and err(r) == "SELF_APPROVAL"


async def test_reject_path_and_resubmit(client, accountant, manager, ledger):
    j = await _submit(client, accountant, ledger, 12000)
    t = await _task_for(client, manager, j["id"])
    r = await client.post(f"/wf/tasks/{t['id']}/reject", headers=manager, json={"comments": "missing support"})
    assert r.status_code == 200 and r.json()["status"] == "REJECTED"
    assert [h["action"] for h in r.json()["history"]] == ["START", "REJECT", "REJECTED"]
    jj = (await client.get(f"/gl/journals/{j['id']}", headers=accountant)).json()
    assert jj["status"] == "REJECTED"
    assert err(await client.post(f"/gl/journals/{j['id']}/post", headers=manager)) == "INVALID_STATUS"
    # edit -> back to DRAFT -> resubmit starts a new instance
    r = await client.patch(f"/gl/journals/{j['id']}", headers=accountant, json={"row_version": jj["row_version"], "description": "support attached"})
    assert r.status_code == 200 and r.json()["status"] == "DRAFT"
    r = await client.post(f"/gl/journals/{j['id']}/submit", headers=accountant)
    assert r.json()["status"] == "PENDING_APPROVAL" and r.json()["wf_instance_id"] != j["wf_instance_id"]
    t2 = await _task_for(client, manager, j["id"])
    assert t2["id"] != t["id"]


async def test_delegate(client, admin, accountant, manager, ledger, seeded):
    # a second GL manager-type approver who is not a GL_MANAGER role member
    delegate = await make_user(client, admin, roles=["GL_ACCOUNTANT"])
    rm = (await client.get("/admin/roles", headers=admin)).json()["items"]
    j = await _submit(client, accountant, ledger, 15000)
    t = await _task_for(client, manager, j["id"])
    r = await client.post(f"/wf/tasks/{t['id']}/delegate", headers=manager, json={"user_id": delegate["id"], "comments": "on leave"})
    assert r.status_code == 200, r.text
    new_task = r.json()
    assert new_task["assignee_user_id"] == delegate["id"] and new_task["status"] == "OPEN"
    assert await _task_for(client, manager, j["id"]) is None          # no longer in the manager's inbox
    mine = await _task_for(client, delegate["headers"], j["id"])
    assert mine and mine["id"] == new_task["id"]
    # the delegate needs wf.task.act to act; GL_ACCOUNTANT does not have it
    r = await client.post(f"/wf/tasks/{new_task['id']}/approve", headers=delegate["headers"], json={})
    assert r.status_code == 403
    sysadmin = next(x["id"] for x in rm if x["code"] == "SYSADMIN")
    await client.put(f"/admin/users/{delegate['id']}/roles", headers=admin, json={"role_ids": [sysadmin]})
    r = await client.post(f"/wf/tasks/{new_task['id']}/approve", headers=delegate["headers"], json={"comments": "ok"})
    assert r.status_code == 200 and r.json()["status"] == "APPROVED"
    inst = r.json()
    assert [h["action"] for h in inst["history"]] == ["START", f"DELEGATE:{delegate['id']}", "APPROVE", "APPROVED"]
    assert [x["status"] for x in inst["tasks"]] == ["DELEGATED", "APPROVED"]
    assert inst["history"][1]["comments"] == "on leave"


async def test_non_assignee_cannot_act(client, admin, accountant, manager, ledger):
    j = await _submit(client, accountant, ledger, 11000)
    t = await _task_for(client, manager, j["id"])
    r = await client.post(f"/wf/tasks/{t['id']}/approve", headers=admin, json={})   # has wf.task.act, not GL_MANAGER
    assert r.status_code == 403 and err(r) == "NOT_ASSIGNEE"


async def test_delegate_to_unknown_or_inactive_user(client, admin, accountant, manager, ledger):
    j = await _submit(client, accountant, ledger, 11000)
    t = await _task_for(client, manager, j["id"])
    r = await client.post(f"/wf/tasks/{t['id']}/delegate", headers=manager, json={"user_id": "00000000-0000-0000-0000-000000000001"})
    assert r.status_code == 422
    u = await make_user(client, admin)
    await client.post(f"/admin/users/{u['id']}/lock", headers=admin)
    r = await client.post(f"/wf/tasks/{t['id']}/delegate", headers=manager, json={"user_id": u["id"]})
    assert r.status_code == 422


async def test_notifications_enqueued_and_delivered_to_inbox(client, accountant, manager, ledger, seeded):
    from app.worker import process_outbox
    tid = seeded["DEMO"]["tenant_id"]
    j = await _submit(client, accountant, ledger, 33333, name="notify-me")
    t = await _task_for(client, manager, j["id"])
    async with app_sql(tid) as conn:
        ev = await conn.fetchrow("SELECT * FROM fnd.event_outbox WHERE event_code = 'wf.task.assigned' AND entity_id = $1::uuid", t["id"])
    assert ev is not None and ev["processed_at"] is None
    import json
    payload = json.loads(ev["payload"]) if isinstance(ev["payload"], str) else ev["payload"]
    assert seeded["DEMO"]["users"]["gl.manager"] in payload["assignees"]
    assert payload["document"]["journal_no"] == j["journal_no"] and payload["entity_id"] == j["id"]
    await process_outbox(tid)
    async with app_sql(tid) as conn:
        msgs = await conn.fetch("SELECT channel_type, recipient_user_id::text AS u, subject, status FROM ntf.message WHERE entity_id = $1::uuid", t["id"])
        assert await conn.fetchval("SELECT processed_at FROM fnd.event_outbox WHERE id = $1", ev["id"]) is not None
    assert {(m["channel_type"], m["u"]) for m in msgs} >= {("IN_APP", seeded["DEMO"]["users"]["gl.manager"]),
                                                            ("EMAIL", seeded["DEMO"]["users"]["gl.manager"])}
    inbox = (await client.get("/notifications/inbox", headers=manager, params={"unread_only": True})).json()["items"]
    m = next(x for x in inbox if x["entity_id"] == t["id"])
    assert m["subject"] == f"Approval needed: {j['journal_no']}" and "notify-me" in m["body"]
    r = await client.post(f"/notifications/{m['id']}/read", headers=manager)
    assert r.status_code == 200 and r.json()["status"] == "READ"
    unread = (await client.get("/notifications/inbox", headers=manager, params={"unread_only": True})).json()["items"]
    assert m["id"] not in {x["id"] for x in unread}
    # another user cannot mark someone else's message
    assert (await client.post(f"/notifications/{m['id']}/read", headers=accountant)).status_code == 404


async def test_posted_event_notifies_creator(client, accountant, manager, ledger, seeded):
    from app.worker import process_outbox
    j = await _submit(client, accountant, ledger, 42, name="posted-notify")
    await client.post(f"/gl/journals/{j['id']}/post", headers=manager)
    await process_outbox(seeded["DEMO"]["tenant_id"])
    inbox = (await client.get("/notifications/inbox", headers=accountant)).json()["items"]
    assert any(x["entity_id"] == j["id"] and j["journal_no"] in x["subject"] for x in inbox)


async def test_workflow_definition_validation_and_activation(client, admin):
    d = (await client.post("/wf/definitions", headers=admin, json={"code": "WF_TEST_X", "name": "x", "entity_code": "x.test"})).json()
    for graph in ({}, {"steps": []}, {"steps": [{"code": "A"}]}, {"steps": [{"code": "A", "assignee": {"role": "R"}}, {"code": "A", "assignee": {"role": "R"}}]},
                  {"steps": [{"code": "A", "type": "SCRIPT", "assignee": {"role": "R"}}]}):
        r = await client.post(f"/wf/definitions/{d['id']}/versions", headers=admin, json={"graph": graph})
        assert r.status_code == 422 and err(r) == "WF_INVALID_GRAPH", graph
    r = await client.post(f"/wf/definitions/{d['id']}/versions", headers=admin, json={
        "graph": {"steps": [{"code": "A", "assignee": {"role": "R"}}]}, "condition": {"field": "x", "op": "~=", "value": 1}})
    assert err(r) == "WF_INVALID_CONDITION"
    v1 = (await client.post(f"/wf/definitions/{d['id']}/versions", headers=admin, json={"graph": {"steps": [{"code": "A", "assignee": {"role": "R"}}]}})).json()
    v2 = (await client.post(f"/wf/definitions/{d['id']}/versions", headers=admin, json={"graph": {"steps": [{"code": "B", "assignee": {"role": "R"}}]}})).json()
    assert (v1["version_no"], v2["version_no"]) == (1, 2)
    assert (await client.post(f"/wf/versions/{v1['id']}/activate", headers=admin)).json()["status"] == "ACTIVE"
    assert (await client.post(f"/wf/versions/{v2['id']}/activate", headers=admin)).json()["status"] == "ACTIVE"
    defs = (await client.get("/wf/definitions", headers=admin, params={"limit": 500})).json()["items"]
    vs = {v["version_no"]: v["status"] for v in next(x for x in defs if x["id"] == d["id"])["versions"]}
    assert vs == {1: "RETIRED", 2: "ACTIVE"}
