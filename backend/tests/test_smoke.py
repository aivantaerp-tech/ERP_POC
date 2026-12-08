from __future__ import annotations

import io

from openpyxl import Workbook, load_workbook

from tests.conftest import journal_body


async def test_login_me_and_bad_password(client, admin):
    r = await client.get("/auth/me", headers=admin)
    assert r.status_code == 200 and r.json()["username"] == "admin"
    assert "gl.journal.post" in r.json()["privileges"]
    r = await client.post("/auth/login", json={"tenant_code": "DEMO", "username": "admin", "password": "wrong"})
    assert r.status_code == 401 and r.json()["error"]["code"] == "INVALID_CREDENTIALS"
    r = await client.get("/auth/me")
    assert r.status_code == 401 and set(r.json()) == {"error"}


async def test_refresh_rotation_and_reuse_revokes_family(client):
    r = await client.post("/auth/login", json={"tenant_code": "DEMO", "username": "gl.manager", "password": "Demo#Test-Passw0rd"})
    rt1 = r.json()["refresh_token"]
    r2 = await client.post("/auth/refresh", json={"refresh_token": rt1})
    assert r2.status_code == 200
    rt2 = r2.json()["refresh_token"]
    assert (await client.post("/auth/refresh", json={"refresh_token": rt1})).status_code == 401   # reuse
    assert (await client.post("/auth/refresh", json={"refresh_token": rt2})).status_code == 401   # family revoked


async def test_journal_approval_post_and_trial_balance(client, accountant, manager, ledger):
    r = await client.post("/gl/journals", headers=accountant, json=journal_body(ledger, "15000.00"))
    assert r.status_code == 201, r.text
    j = r.json()
    j = (await client.post(f"/gl/journals/{j['id']}/submit", headers=accountant)).json()
    assert j["status"] == "PENDING_APPROVAL"
    tasks = (await client.get("/wf/tasks/mine", headers=manager)).json()["items"]
    task = next(t for t in tasks if t["entity_id"] == j["id"])
    r = await client.post(f"/wf/tasks/{task['id']}/approve", headers=manager, json={"comments": "ok"})
    assert r.status_code == 200 and r.json()["status"] == "APPROVED"
    r = await client.post(f"/gl/journals/{j['id']}/post", headers=manager)
    assert r.status_code == 200 and r.json()["status"] == "POSTED"
    tb = (await client.get("/gl/trial-balance", headers=accountant,
                           params={"ledger_id": ledger["id"], "period_id": ledger["open_period"]["id"]})).json()
    row = next(i for i in tb["items"] if i["account"] == "01-1000-6100")
    assert row["period_dr"] >= 15000
    assert tb["totals"]["period_dr"] == tb["totals"]["period_cr"]
    x = await client.get("/gl/trial-balance", headers=accountant,
                         params={"ledger_id": ledger["id"], "period_id": ledger["open_period"]["id"], "format": "xlsx"})
    assert x.status_code == 200 and load_workbook(io.BytesIO(x.content)).active["A2"].value == "account"


async def test_self_approval_blocked(client, manager, ledger):
    j = (await client.post("/gl/journals", headers=manager, json=journal_body(ledger, 50000))).json()
    await client.post(f"/gl/journals/{j['id']}/submit", headers=manager)
    task = next(t for t in (await client.get("/wf/tasks/mine", headers=manager)).json()["items"] if t["entity_id"] == j["id"])
    r = await client.post(f"/wf/tasks/{task['id']}/approve", headers=manager, json={})
    assert r.status_code == 403 and r.json()["error"]["code"] == "SELF_APPROVAL"


async def test_unbalanced_and_stale_row(client, accountant, ledger):
    body = journal_body(ledger, 10)
    body["lines"][1]["entered_cr"] = "9"
    j = (await client.post("/gl/journals", headers=accountant, json=body)).json()
    r = await client.post(f"/gl/journals/{j['id']}/submit", headers=accountant)
    assert r.status_code == 422 and r.json()["error"]["code"] == "JOURNAL_UNBALANCED"
    r = await client.patch(f"/gl/journals/{j['id']}", headers=accountant, json={"row_version": j["row_version"] + 5, "name": "x"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "STALE_ROW"


async def test_tenant_isolation(client, accountant, acme_admin, ledger):
    j = (await client.post("/gl/journals", headers=accountant, json=journal_body(ledger, 5))).json()
    r = await client.get(f"/gl/journals/{j['id']}", headers=acme_admin)
    assert r.status_code == 404
    items = (await client.get("/gl/journals", headers=acme_admin)).json()["items"]
    assert all(i["id"] != j["id"] for i in items)


async def test_api_key_scopes(client, admin, seeded):
    cl = (await client.post("/api-hub/clients", headers=admin,
                            json={"name": "erp-it", "run_as_user_id": seeded["DEMO"]["users"]["admin"]})).json()
    key = (await client.post(f"/api-hub/clients/{cl['id']}/keys", headers=admin, json={"scopes": ["gl.journal.view"]})).json()["key"]
    assert (await client.get("/gl/journals", headers={"X-API-Key": key})).status_code == 200
    r = await client.get("/admin/users", headers={"X-API-Key": key})
    assert r.status_code == 403   # run-as user is admin, but the key is not scoped for it
    assert (await client.get("/gl/journals", headers={"X-API-Key": key[:-2] + "xx"})).status_code == 401


async def test_import_validate_and_load_journals(client, accountant, ledger):
    t = await client.get("/imports/templates/GL_JOURNALS/file", headers=accountant)
    header = [c.value for c in load_workbook(io.BytesIO(t.content)).active[1]]
    assert "attr.reference_no" in header
    wb = Workbook()
    ws = wb.active
    ws.append(header)
    d = ledger["open_period"]["start_date"]
    row = dict.fromkeys(header)
    ws.append([{**row, "journal_ref": "IMP1", "ledger_code": "US_PRIMARY", "accounting_date": d, "category_code": "ACCRUAL",
                "currency_code": "USD", "account": "01-0000-1000", "debit": 50}[h] for h in header])
    ws.append([{**row, "journal_ref": "IMP1", "ledger_code": "US_PRIMARY", "accounting_date": d, "category_code": "ACCRUAL",
                "currency_code": "USD", "account": "01-0000-4000", "credit": 50}[h] for h in header])
    ws.append([{**row, "journal_ref": "IMP2", "ledger_code": "US_PRIMARY", "accounting_date": d, "category_code": "ACCRUAL",
                "currency_code": "USD", "account": "99-0000-4000", "credit": 5}[h] for h in header])
    buf = io.BytesIO()
    wb.save(buf)
    for mode, ok_status in (("VALIDATE", "VALIDATED"), ("LOAD", "COMPLETED")):
        r = await client.post("/imports", headers=accountant, data={"template_code": "GL_JOURNALS", "mode": mode},
                              files={"file": ("journals.xlsx", buf.getvalue())})
        assert r.status_code == 201, r.text
        job = r.json()
        assert job["status"] == ok_status and job["ok_rows"] == 2 and job["error_rows"] == 1
    errs = (await client.get(f"/imports/{job['id']}/rows", headers=accountant, params={"status": "ERROR"})).json()
    assert errs["total"] == 1 and errs["items"][0]["row_no"] == 4


async def test_admin_user_lifecycle(client, admin, login):
    r = await client.post("/admin/users", headers=admin, json={"username": "temp.user", "email": "temp@demo.example",
                                                               "display_name": "Temp"})
    assert r.status_code == 201
    u = r.json()
    hdr = await login("DEMO", "temp.user", u["temporary_password"])
    r = await client.get("/gl/journals", headers=hdr)
    assert r.json()["error"]["code"] == "PASSWORD_CHANGE_REQUIRED"
    r = await client.post("/auth/change-password", headers=hdr,
                          json={"current_password": u["temporary_password"], "new_password": "short"})
    assert r.json()["error"]["code"] == "PASSWORD_POLICY"
    r = await client.post("/auth/change-password", headers=hdr,
                          json={"current_password": u["temporary_password"], "new_password": "N3w-Strong#Password"})
    assert r.status_code == 204
    r = await client.post("/auth/change-password", headers=hdr,
                          json={"current_password": "N3w-Strong#Password", "new_password": u["temporary_password"]})
    assert r.json()["error"]["code"] == "PASSWORD_REUSED"
    audit = (await client.get("/admin/audit", headers=admin, params={"entity_code": "sec.app_user", "action": "LOGIN"})).json()
    assert audit["total"] >= 1
