"""Frontend <-> backend contract.

Each test encodes an assumption the React app makes (frontend/README.md "Contract assumptions" and the request
bodies built in frontend/src/api/*.ts and pages/*) and checks it against the real backend. A mismatch is an
xfail(strict) BUG so it shows up in the report and flips to a failure once fixed.
"""
from __future__ import annotations

import pytest

from tests.conftest import journal_body
from tests.helpers import err, make_user, uniq


# ---------------------------------------------------------------- auth
async def test_login_response_shape(client):
    r = await client.post("/auth/login", json={"tenant_code": "DEMO", "username": "gl.accountant", "password": "Demo#Test-Passw0rd"})
    b = r.json()
    assert {"access_token", "refresh_token", "expires_in", "user"} <= set(b)
    assert {"id", "username", "display_name", "must_change_password", "privileges"} <= set(b["user"])
    assert isinstance(b["user"]["privileges"], list)


async def test_refresh_response_includes_user(client):
    r = await client.post("/auth/login", json={"tenant_code": "DEMO", "username": "gl.accountant", "password": "Demo#Test-Passw0rd"})
    r2 = await client.post("/auth/refresh", json={"refresh_token": r.json()["refresh_token"]})
    b = r2.json()
    assert {"access_token", "refresh_token", "expires_in", "user"} <= set(b)
    assert b["user"]["username"] == "gl.accountant" and "privileges" in b["user"]


async def test_me_shape(client, accountant):
    b = (await client.get("/auth/me", headers=accountant)).json()
    assert {"id", "username", "display_name", "must_change_password", "privileges", "locale"} <= set(b)


async def test_error_envelope_shape(client):
    r = await client.post("/auth/login", json={"tenant_code": "DEMO", "username": "x", "password": "y"})
    e = r.json()["error"]
    assert isinstance(e["code"], str) and isinstance(e["message"], str) and isinstance(e["details"], dict)


# ---------------------------------------------------------------- admin
async def test_user_detail_includes_roles_and_users_accept_q(client, admin, seeded):
    u = (await client.get(f"/admin/users/{seeded['DEMO']['users']['gl.accountant']}", headers=admin)).json()
    assert [r["code"] for r in u["roles"]] == ["GL_ACCOUNTANT"] and {"id", "code", "name"} <= set(u["roles"][0])
    assert {"id", "username", "email", "display_name", "status", "must_change_password", "locale", "row_version"} <= set(u)
    r = (await client.get("/admin/users", headers=admin, params={"q": "accountant"})).json()
    assert [x["username"] for x in r["items"]] == ["gl.accountant"]


async def test_role_detail_includes_privileges(client, admin):
    roles = (await client.get("/admin/roles", headers=admin)).json()["items"]
    r = next(x for x in roles if x["code"] == "GL_ACCOUNTANT")
    d = (await client.get(f"/admin/roles/{r['id']}", headers=admin)).json()
    assert sorted(d["privileges"]) == ["gl.journal.create", "gl.journal.view", "imp.run"]
    assert {"id", "code", "name", "is_system"} <= set(d)
    assert isinstance(r["privileges"], list)            # list endpoint too (RolesPage checklist)


async def test_audit_entry_shape(client, admin):
    a = (await client.get("/admin/audit", headers=admin, params={"limit": 1})).json()["items"][0]
    assert {"id", "occurred_at", "user_id", "action", "entity_code", "entity_id", "old_values", "new_values", "ip_address", "request_id"} <= set(a)


@pytest.mark.xfail(reason="BUG (contract): UsersPage loads the user into the form with setFieldsValue({...user}); for a LOCKED "
                          "user it PATCHes status='LOCKED', but UserPatch only accepts ACTIVE|DISABLED -> 422", strict=True)
async def test_users_page_save_of_locked_user(client, admin):
    u = await make_user(client, admin, activate=False)
    locked = (await client.post(f"/admin/users/{u['id']}/lock", headers=admin)).json()
    body = {"email": locked["email"], "display_name": "Renamed", "phone": None, "locale": locked["locale"],
            "status": locked["status"], "row_version": locked["row_version"]}
    r = await client.patch(f"/admin/users/{u['id']}", headers=admin, json=body)
    assert r.status_code == 200, r.text


# ---------------------------------------------------------------- flexfields
async def test_flex_fields_shape(client, accountant):
    r = await client.get("/flex/fields", headers=accountant, params={"entity_code": "gl.journal_header", "context_code": "ACCRUAL", "limit": 500})
    b = r.json()
    assert set(b) == {"items", "total"} and b["total"] == len(b["items"]) >= 1
    f = b["items"][0]
    assert {"id", "context_code", "field_code", "label", "data_type", "is_required", "max_length", "min_value", "max_value",
            "regex", "default_value", "display_order", "is_enabled", "lookup_type_code"} <= set(f)


async def test_flex_lookup_field_exposes_lookup_type_code_and_values_endpoint(client, flx):
    h = flx["admin"]
    lt = uniq("CT_").upper()
    await client.post("/lookups", headers=h, json={"code": lt, "name": "x"})
    await client.post(f"/lookups/{lt}/values", headers=h, json={"code": "A", "meaning": "Alpha"})
    await client.post("/flex/fields", headers=h, json={"entity_code": "gl.ledger", "field_code": uniq("lk_"), "label": "l",
                                                        "data_type": "LOOKUP", "lookup_type_code": lt})
    f = next(x for x in (await client.get("/flex/fields", headers=h, params={"entity_code": "gl.ledger"})).json()["items"]
             if x["data_type"] == "LOOKUP")
    assert f["lookup_type_code"]
    vals = (await client.get(f"/lookups/{f['lookup_type_code']}/values", headers=h, params={"limit": 500})).json()
    assert {"code", "meaning"} <= set(vals["items"][0])


async def test_dff_invalid_header_details_are_fields_map(client, accountant, ledger):
    r = await client.post("/gl/journals", headers=accountant, json=journal_body(ledger, 1, attributes={"reference_no": "x" * 40, "zzz": 1}))
    assert r.status_code == 422 and err(r) == "DFF_INVALID"
    fields = r.json()["error"]["details"]["fields"]
    assert set(fields) == {"reference_no", "zzz"} and all(isinstance(v, str) for v in fields.values())


async def test_dff_invalid_line_details_match_frontend(client, flx):
    h = flx["admin"]
    await client.post("/flex/fields", headers=h, json={"entity_code": "gl.journal_line", "field_code": "ctr_line", "label": "x",
                                                        "data_type": "NUMBER", "max_value": 5})
    led = (await client.get("/gl/ledgers", headers=h)).json()["items"][0]
    periods = (await client.get(f"/gl/ledgers/{led['id']}/periods", headers=h)).json()["items"]
    led["open_period"] = next(p for p in periods if p["status"] == "OPEN")
    body = journal_body(led, 1)
    body["lines"][0]["attributes"] = {"ctr_line": 99}
    r = await client.post("/gl/journals", headers=h, json=body)
    # Shape consumed by frontend dffErrorsFromError(err, 'lines[0]') (aligned on the frontend side during this run;
    # originally the UI expected DFF_INVALID with 'lines[0].attributes.<code>' keys and never showed line errors).
    assert r.status_code == 422 and err(r) == "INVALID_LINES"
    line = r.json()["error"]["details"]["lines"]["1"]
    assert line["code"] == "DFF_INVALID" and set(line["details"]["fields"]) == {"ctr_line"}


async def test_kff_structures_include_segments(client, accountant):
    s = (await client.get("/flex/kff/structures", headers=accountant, params={"limit": 200})).json()["items"][0]
    assert {"id", "kff_code", "code", "name", "delimiter", "is_frozen", "segments"} <= set(s)
    assert {"id", "structure_id", "segment_num", "code", "name", "qualifier", "value_length", "is_required"} <= set(s["segments"][0])


async def test_kff_combination_shape(client, manager, ledger):
    r = await client.post(f"/flex/kff/structures/{ledger['coa_structure_id']}/combinations", headers=manager, json={"segments": ["01", "0000", "1000"]})
    assert {"id", "structure_id", "concatenated", "segments", "account_type", "is_enabled"} <= set(r.json())


@pytest.mark.xfail(reason="BUG (contract): DFF designer (DffDesignerPage) POSTs lookup_type_id for LOOKUP fields; "
                          "POST /flex/fields only accepts lookup_type_code (extra=forbid) -> 422, LOOKUP fields cannot be created from the UI",
                   strict=True)
async def test_dff_designer_create_lookup_field_payload(client, flx):
    h = flx["admin"]
    lt = (await client.post("/lookups", headers=h, json={"code": uniq("DZ_").upper(), "name": "x"})).json()
    body = {"field_code": uniq("ui_"), "label": "From UI", "data_type": "LOOKUP", "context_code": "GLOBAL",
            "lookup_type_id": lt["id"], "display_order": 0, "is_required": False, "is_enabled": True, "is_searchable": False,
            "entity_code": "gl.ledger"}
    r = await client.post("/flex/fields", headers=h, json=body)
    assert r.status_code == 201, r.text


@pytest.mark.xfail(reason="BUG (contract): DFF designer PATCHes the whole form (entity_code, field_code, data_type, context_code, "
                          "is_searchable, ...) but FieldPatch forbids those keys -> every edit from the UI fails with 422", strict=True)
async def test_dff_designer_update_payload(client, flx):
    h = flx["admin"]
    f = (await client.post("/flex/fields", headers=h, json={"entity_code": "gl.ledger", "field_code": uniq("ed_"), "label": "x",
                                                            "data_type": "TEXT"})).json()
    body = {k: f[k] for k in ("field_code", "label", "data_type", "context_code", "max_length", "regex", "default_value",
                              "display_order", "is_required", "is_enabled", "is_searchable")}
    body.update(label="Edited", entity_code="gl.ledger")
    r = await client.patch(f"/flex/fields/{f['id']}", headers=h, json=body)
    assert r.status_code == 200, r.text


# ---------------------------------------------------------------- GL
async def test_journal_get_has_lines_account_and_period_name(client, accountant, ledger):
    j = (await client.post("/gl/journals", headers=accountant, json=journal_body(ledger, "12.50"))).json()
    g = (await client.get(f"/gl/journals/{j['id']}", headers=accountant)).json()
    assert g["period_name"] == ledger["open_period"]["name"]
    assert [ln["account"] for ln in g["lines"]] == ["01-1000-6100", "01-0000-2000"]
    assert isinstance(g["total_dr"], (int, float)) and isinstance(g["lines"][0]["entered_dr"], (int, float))
    assert g["lines"][1]["entered_dr"] is None
    assert {"id", "ledger_id", "period_id", "journal_no", "name", "description", "source_code", "category_code", "accounting_date",
            "currency_code", "exchange_rate", "status", "total_dr", "total_cr", "reversal_of_id", "wf_instance_id", "posted_at",
            "attributes", "row_version"} <= set(g)
    assert {"id", "line_no", "ccid", "account", "entered_dr", "entered_cr", "description", "attributes"} <= set(g["lines"][0])
    lst = (await client.get("/gl/journals", headers=accountant, params={"q": j["journal_no"]})).json()["items"][0]
    assert lst["period_name"] == ledger["open_period"]["name"]


async def test_periods_expose_id_and_status(client, accountant, ledger):
    p = (await client.get(f"/gl/ledgers/{ledger['id']}/periods", headers=accountant, params={"limit": 500})).json()["items"][0]
    assert ("period_id" in p or "id" in p) and p["status"] in ("NEVER_OPENED", "FUTURE", "OPEN", "CLOSED", "PERMANENTLY_CLOSED")
    assert {"name", "fiscal_year", "period_num", "start_date", "end_date", "is_adjusting"} <= set(p)


async def test_trial_balance_json_shape(client, accountant, ledger):
    b = (await client.get("/gl/trial-balance", headers=accountant, params={"ledger_id": ledger["id"], "period_id": ledger["open_period"]["id"]})).json()
    assert {"items", "total", "totals"} <= set(b)
    for it in b["items"]:
        assert {"account", "account_type", "currency_code", "begin_balance", "period_dr", "period_cr", "end_balance"} <= set(it)


@pytest.mark.xfail(reason="BUG (contract): JournalEditPage saves an existing journal with the full JournalInput incl. ledger_id; "
                          "JournalPatch is extra=forbid and has no ledger_id -> PATCH /gl/journals/{id} always 422 from the UI",
                   strict=True)
async def test_journal_edit_page_update_payload(client, accountant, ledger):
    j = (await client.post("/gl/journals", headers=accountant, json=journal_body(ledger, 5))).json()
    body = {"ledger_id": j["ledger_id"], "name": "Edited in UI", "description": None, "category_code": j["category_code"],
            "accounting_date": j["accounting_date"], "currency_code": j["currency_code"], "exchange_rate": j["exchange_rate"],
            "attributes": j["attributes"],
            "lines": [{"account": ln["account"], "entered_dr": ln["entered_dr"], "entered_cr": ln["entered_cr"],
                       "description": None, "attributes": ln["attributes"]} for ln in j["lines"]],
            "row_version": j["row_version"]}
    r = await client.patch(f"/gl/journals/{j['id']}", headers=accountant, json=body)
    assert r.status_code == 200, r.text


async def test_journal_edit_page_create_payload(client, accountant, ledger):
    """Create uses the same JournalInput (row_version is undefined -> dropped by JSON.stringify)."""
    body = {"ledger_id": ledger["id"], "name": "From UI", "description": None, "category_code": "ADJUSTMENT",
            "accounting_date": ledger["open_period"]["start_date"], "currency_code": "USD", "exchange_rate": 1, "attributes": {},
            "lines": [{"account": "01-1000-6100", "entered_dr": 5, "entered_cr": None, "description": None, "attributes": {}},
                      {"account": "01-0000-2000", "entered_dr": None, "entered_cr": 5, "description": None, "attributes": {}}]}
    r = await client.post("/gl/journals", headers=accountant, json=body)
    assert r.status_code == 201, r.text


# ---------------------------------------------------------------- orgs
@pytest.mark.xfail(reason="BUG (contract): OrgsPage PATCHes {...form, attributes, row_version} incl. code and org_type; "
                          "OrgPatch forbids them -> editing an organization from the UI fails with 422", strict=True)
async def test_orgs_page_update_payload(client, admin):
    o = (await client.post("/orgs", headers=admin, json={"org_type": "BRANCH", "code": uniq("UI"), "name": "x"})).json()
    body = {"code": o["code"], "name": "Renamed", "org_type": o["org_type"], "parent_id": None, "currency_code": None,
            "country_code": None, "tax_reg_no": None, "is_active": True, "attributes": {}, "row_version": o["row_version"]}
    r = await client.patch(f"/orgs/{o['id']}", headers=admin, json=body)
    assert r.status_code == 200, r.text


async def test_orgs_page_create_payload(client, admin):
    body = {"code": uniq("UI"), "name": "x", "org_type": "BRANCH", "parent_id": None, "currency_code": "USD", "country_code": "US",
            "tax_reg_no": None, "is_active": True, "attributes": {}}
    assert (await client.post("/orgs", headers=admin, json=body)).status_code == 201


# ---------------------------------------------------------------- workflow + notifications
@pytest.fixture(scope="module")
async def pending_task(client, accountant, manager, ledger):
    j = (await client.post("/gl/journals", headers=accountant, json=journal_body(ledger, 20001, name="contract"))).json()
    await client.post(f"/gl/journals/{j['id']}/submit", headers=accountant)
    tasks = (await client.get("/wf/tasks/mine", headers=manager, params={"status": "OPEN", "limit": 200})).json()["items"]
    return next(t for t in tasks if t["entity_id"] == j["id"]), j


async def test_tasks_include_entity_code_and_id(pending_task):
    t, j = pending_task
    assert t["entity_code"] == "gl.journal_header" and t["entity_id"] == j["id"]
    assert {"id", "instance_id", "step_code", "status", "assignee_user_id", "assignee_role_id", "due_at", "created_at"} <= set(t)


@pytest.mark.xfail(reason="BUG (contract): /wf/tasks/mine items carry the document as 'document', not 'summary' "
                          "(InboxPage reads task.summary -> journal no / amount never shown)", strict=True)
async def test_tasks_include_summary(pending_task):
    t, j = pending_task
    assert isinstance(t.get("summary"), dict) and t["summary"].get("journal_no") == j["journal_no"]


async def test_instance_shape(client, accountant, pending_task):
    t, j = pending_task
    inst = (await client.get(f"/wf/instances/{t['instance_id']}", headers=accountant)).json()
    assert {"id", "entity_code", "entity_id", "status", "current_step", "context", "started_at", "completed_at", "tasks", "history"} <= set(inst)
    assert {"id", "task_id", "action", "actor_id", "comments", "occurred_at"} <= set(inst["history"][0])


async def test_delegate_accepts_comments(client, admin, accountant, manager, ledger, seeded):
    j = (await client.post("/gl/journals", headers=accountant, json=journal_body(ledger, 20002))).json()
    await client.post(f"/gl/journals/{j['id']}/submit", headers=accountant)
    t = next(t for t in (await client.get("/wf/tasks/mine", headers=manager)).json()["items"] if t["entity_id"] == j["id"])
    r = await client.post(f"/wf/tasks/{t['id']}/delegate", headers=manager, json={"user_id": seeded["DEMO"]["users"]["admin"], "comments": "pls"})
    assert r.status_code == 200, r.text


@pytest.mark.xfail(reason="BUG (contract): NotificationBell calls /notifications/inbox?unread=true but the backend only knows "
                          "unread_only; 'unread' is silently ignored and read messages are returned (total is wrong)", strict=True)
async def test_inbox_accepts_unread_true(client, accountant, manager, pending_task, seeded):
    from app.worker import process_outbox
    await process_outbox(seeded["DEMO"]["tenant_id"])
    items = (await client.get("/notifications/inbox", headers=manager)).json()["items"]
    assert items
    await client.post(f"/notifications/{items[0]['id']}/read", headers=manager)
    r = (await client.get("/notifications/inbox", headers=manager, params={"unread": "true", "limit": 500})).json()
    assert all(m["read_at"] is None for m in r["items"])


async def test_inbox_message_shape(client, manager, pending_task, seeded):
    from app.worker import process_outbox
    await process_outbox(seeded["DEMO"]["tenant_id"])
    m = (await client.get("/notifications/inbox", headers=manager)).json()["items"][0]
    assert {"id", "subject", "body", "entity_code", "entity_id", "status", "created_at", "read_at"} <= set(m)


# ---------------------------------------------------------------- API hub / imports
async def test_api_key_create_response(client, admin, seeded):
    cl = (await client.post("/api-hub/clients", headers=admin, json={"name": uniq(), "run_as_user_id": seeded["DEMO"]["users"]["admin"]})).json()
    k = (await client.post(f"/api-hub/clients/{cl['id']}/keys", headers=admin, json={"scopes": ["gl.journal.view"], "expires_at": None})).json()
    assert {"key", "id", "key_prefix"} <= set(k)
    lst = (await client.get("/api-hub/clients", headers=admin, params={"limit": 200})).json()["items"]
    c = next(x for x in lst if x["id"] == cl["id"])
    assert {"id", "name", "run_as_user_id", "is_enabled", "rate_limit_per_min", "allowed_ips", "created_at", "keys"} <= set(c)


@pytest.mark.xfail(reason="BUG (contract): ApiHubPage sends a user-chosen 'secret' when creating a webhook; WebhookIn forbids it "
                          "(server generates the secret) -> 422, webhooks cannot be created from the UI", strict=True)
async def test_api_hub_page_create_webhook_payload(client, admin):
    r = await client.post("/api-hub/webhooks", headers=admin, json={"event_code": "gl.journal.posted", "target_url": "https://hooks.example/x",
                                                                    "secret": "a-very-long-shared-secret"})
    assert r.status_code == 201, r.text


async def test_import_job_and_rows_shape(client, accountant):
    r = await client.post("/imports", headers=accountant, data={"template_code": "GL_JOURNALS", "mode": "VALIDATE"},
                          files={"file": ("x.csv", b"journal_ref,ledger_code\nA,\n")})
    job = r.json()
    assert {"id", "template_code", "file_name", "mode", "status", "total_rows", "ok_rows", "error_rows", "created_at", "finished_at"} <= set(job)
    rows = (await client.get(f"/imports/{job['id']}/rows", headers=accountant, params={"limit": 500})).json()["items"]
    assert {"row_no", "data", "status", "errors"} <= set(rows[0]) and isinstance(rows[0]["errors"], dict)
    t = (await client.get("/imports/templates", headers=accountant, params={"limit": 200})).json()["items"][0]
    assert {"code", "target_entity", "columns", "privilege_code"} <= set(t)
