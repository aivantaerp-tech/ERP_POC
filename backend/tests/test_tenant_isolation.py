"""Tenant isolation (RLS) through the API and directly in SQL, plus ledger data-access security."""
from __future__ import annotations

import asyncpg
import pytest

from tests.conftest import journal_body
from tests.helpers import app_sql, dsn, err, uniq


@pytest.fixture(scope="module")
async def demo(client, admin, accountant, manager, seeded, ledger):
    """Create one DEMO object of every kind and collect ids."""
    from app.worker import process_outbox
    d: dict = {"tenant_id": seeded["DEMO"]["tenant_id"], "ledger_id": ledger["id"],
               "period_id": ledger["open_period"]["id"], "calendar_id": ledger["calendar_id"],
               "structure_id": ledger["coa_structure_id"], "users": seeded["DEMO"]["users"]}
    j = (await client.post("/gl/journals", headers=accountant, json=journal_body(ledger, 20000, name="iso"))).json()
    j = (await client.post(f"/gl/journals/{j['id']}/submit", headers=accountant)).json()
    d["journal_id"], d["wf_instance_id"] = j["id"], j["wf_instance_id"]
    d["task_id"] = next(t["id"] for t in (await client.get("/wf/tasks/mine", headers=manager)).json()["items"]
                        if t["entity_id"] == j["id"])
    small = (await client.post("/gl/journals", headers=accountant, json=journal_body(ledger, 7, name="iso-posted"))).json()
    await client.post(f"/gl/journals/{small['id']}/submit", headers=accountant)
    assert (await client.post(f"/gl/journals/{small['id']}/post", headers=manager)).status_code == 200
    d["posted_journal_id"] = small["id"]
    d["org_id"] = (await client.post("/orgs", headers=admin, json={"org_type": "BRANCH", "code": uniq("ISO"), "name": "iso"})).json()["id"]
    lt = uniq("ISO_").upper()
    assert (await client.post("/lookups", headers=admin, json={"code": lt, "name": "iso"})).status_code == 201
    assert (await client.post(f"/lookups/{lt}/values", headers=admin, json={"code": "A", "meaning": "a"})).status_code == 201
    d["lookup_code"] = lt
    d["field_id"] = (await client.post("/flex/fields", headers=admin, json={
        "entity_code": "gl.ledger", "field_code": uniq("iso_"), "label": "iso", "data_type": "TEXT"})).json()["id"]
    cl = (await client.post("/api-hub/clients", headers=admin, json={"name": uniq(), "run_as_user_id": d["users"]["admin"]})).json()
    d["client_id"] = cl["id"]
    d["key_id"] = (await client.post(f"/api-hub/clients/{cl['id']}/keys", headers=admin, json={"scopes": ["gl.journal.view"]})).json()["id"]
    d["webhook_id"] = (await client.post("/api-hub/webhooks", headers=admin, json={
        "event_code": "gl.journal.posted", "target_url": "https://example.invalid/h"})).json()["id"]
    wf = (await client.post("/wf/definitions", headers=admin, json={"code": uniq("ISO"), "name": "iso", "entity_code": "x.iso"})).json()
    d["wf_definition_id"] = wf["id"]
    d["wf_version_id"] = (await client.post(f"/wf/definitions/{wf['id']}/versions", headers=admin, json={
        "graph": {"steps": [{"code": "A", "assignee": {"role": "GL_MANAGER"}}]}})).json()["id"]
    job = await client.post("/imports", headers=accountant, data={"template_code": "GL_JOURNALS", "mode": "VALIDATE"},
                            files={"file": ("j.csv", b"journal_ref,ledger_code\nX,US_PRIMARY\n")})
    d["import_job_id"] = job.json()["id"]
    d["role_id"] = (await client.get("/admin/roles", headers=admin)).json()["items"][0]["id"]
    s = (await client.get(f"/flex/kff/structures/{ledger['coa_structure_id']}", headers=admin)).json()
    d["segment_id"] = s["segments"][0]["id"]
    await process_outbox(d["tenant_id"])
    inbox = (await client.get("/notifications/inbox", headers=manager)).json()["items"]
    assert inbox, "worker should have produced an IN_APP message for the manager"
    d["message_id"] = inbox[0]["id"]
    return d


# ---------------------------------------------------------------- API: lists
LISTS = ["/admin/users", "/admin/roles", "/admin/audit", "/flex/fields?entity_code=gl.ledger&include_disabled=true",
         "/flex/fields?entity_code=gl.journal_header", "/flex/kff/structures", "/wf/definitions", "/wf/tasks/mine",
         "/notifications/inbox", "/ntf/templates", "/ntf/rules", "/ntf/channels", "/api-hub/clients", "/api-hub/webhooks",
         "/imports", "/orgs", "/lookups", "/gl/calendars", "/gl/ledgers", "/gl/journals",
         "/gl/journals?status=POSTED", "/gl/journals?q=iso"]


@pytest.mark.parametrize("path", LISTS)
async def test_lists_do_not_leak_demo_rows(client, admin, manager, acme_admin, demo, path):
    sep = "&" if "?" in path else "?"
    mine = await client.get(f"{path}{sep}limit=500", headers=acme_admin)
    assert mine.status_code == 200, mine.text
    theirs = set()
    for h in (admin, manager):
        r = await client.get(f"{path}{sep}limit=500", headers=h)
        if r.status_code != 200:
            continue
        theirs |= {str(i.get("id")) for i in r.json()["items"]}
    leaked = {str(i.get("id")) for i in mine.json()["items"]} & theirs
    assert not leaked
    assert demo["tenant_id"] not in mine.text


@pytest.mark.parametrize("path", [
    "/flex/kff/segments/{segment_id}/values", "/flex/kff/structures/{structure_id}/cross-validation-rules",
    "/gl/calendars/{calendar_id}/periods", "/gl/journals?ledger_id={ledger_id}"])
async def test_lists_scoped_by_demo_parent_are_empty(client, acme_admin, demo, path):
    r = await client.get(path.format(**demo), headers=acme_admin)
    assert r.status_code == 200 and r.json()["items"] == [] and r.json()["total"] == 0


# ---------------------------------------------------------------- API: GET by id
@pytest.mark.parametrize("path", [
    "/gl/journals/{journal_id}", "/gl/journals/{posted_journal_id}/qr", "/gl/ledgers/{ledger_id}",
    "/gl/ledgers/{ledger_id}/periods", "/gl/trial-balance?ledger_id={ledger_id}&period_id={period_id}",
    "/admin/users/{users[gl.accountant]}", "/admin/roles/{role_id}", "/orgs/{org_id}",
    "/flex/kff/structures/{structure_id}", "/wf/instances/{wf_instance_id}", "/imports/{import_job_id}",
    "/imports/{import_job_id}/rows", "/lookups/{lookup_code}/values"])
async def test_get_by_id_returns_404(client, acme_admin, demo, path):
    r = await client.get(path.format(**demo), headers=acme_admin)
    assert r.status_code == 404, (r.status_code, r.text)


async def test_audit_filter_by_demo_entity_is_empty(client, acme_admin, demo):
    r = await client.get("/admin/audit", headers=acme_admin, params={"entity_id": demo["journal_id"]})
    assert r.json()["total"] == 0


# ---------------------------------------------------------------- API: writes with DEMO ids
WRITES = [
    ("POST", "/gl/journals", lambda d, L: journal_body({"id": d["ledger_id"], "open_period": {"start_date": "2027-01-15"}}, 5), (404,)),
    ("PATCH", "/gl/journals/{journal_id}", lambda d, L: {"row_version": 1, "name": "pwned"}, (404,)),
    ("POST", "/gl/journals/{journal_id}/submit", None, (404,)),
    ("POST", "/gl/journals/{journal_id}/post", None, (404,)),
    ("POST", "/gl/journals/{posted_journal_id}/reverse", lambda d, L: {}, (404,)),
    ("POST", "/gl/ledgers/{ledger_id}/periods/{period_id}/close", None, (404,)),
    ("POST", "/gl/calendars/{calendar_id}/periods/generate", lambda d, L: {"fiscal_year": 2031}, (404,)),
    ("POST", "/admin/users/{users[gl.accountant]}/lock", None, (404,)),
    ("POST", "/admin/users/{users[gl.accountant]}/unlock", None, (404,)),
    ("POST", "/admin/users/{users[gl.accountant]}/reset-password", None, (404,)),
    ("PUT", "/admin/users/{users[gl.accountant]}/roles", lambda d, L: {"role_ids": []}, (404,)),
    ("PATCH", "/admin/users/{users[gl.accountant]}", lambda d, L: {"row_version": 1, "status": "DISABLED"}, (404,)),
    ("PATCH", "/admin/roles/{role_id}", lambda d, L: {"name": "pwned"}, (404,)),
    ("PUT", "/admin/roles/{role_id}/privileges", lambda d, L: {"privilege_codes": []}, (404,)),
    ("POST", "/admin/roles", lambda d, L: {"code": uniq("X").upper(), "name": "x", "inherits_role_ids": [d["role_id"]]}, (422,)),
    ("PATCH", "/orgs/{org_id}", lambda d, L: {"row_version": 1, "name": "pwned"}, (404,)),
    ("POST", "/orgs", lambda d, L: {"org_type": "BRANCH", "code": uniq("X"), "name": "x", "parent_id": d["org_id"]}, (422,)),
    ("POST", "/lookups/{lookup_code}/values", lambda d, L: {"code": "Z", "meaning": "z"}, (404,)),
    ("PATCH", "/flex/fields/{field_id}", lambda d, L: {"label": "pwned"}, (404,)),
    ("DELETE", "/flex/fields/{field_id}", None, (404,)),
    ("POST", "/flex/kff/structures/{structure_id}/segments", lambda d, L: {"segment_num": 9, "code": "X", "name": "x", "value_length": 2}, (404,)),
    ("POST", "/flex/kff/segments/{segment_id}/values", lambda d, L: {"value": "77", "description": "x"}, (404,)),
    ("POST", "/flex/kff/structures/{structure_id}/combinations", lambda d, L: {"segments": ["01", "0000", "1000"]}, (404,)),
    ("POST", "/flex/kff/structures/{structure_id}/cross-validation-rules", lambda d, L: {"name": "x", "error_message": "x"}, (404,)),
    ("POST", "/wf/tasks/{task_id}/approve", lambda d, L: {}, (404,)),
    ("POST", "/wf/tasks/{task_id}/reject", lambda d, L: {}, (404,)),
    ("POST", "/wf/tasks/{task_id}/delegate", lambda d, L: {"user_id": d["users"]["admin"]}, (404,)),
    ("POST", "/wf/definitions/{wf_definition_id}/versions", lambda d, L: {"graph": {"steps": [{"code": "A", "assignee": {"role": "X"}}]}}, (404,)),
    ("POST", "/wf/versions/{wf_version_id}/activate", None, (404,)),
    ("POST", "/notifications/{message_id}/read", None, (404,)),
    ("POST", "/api-hub/clients", lambda d, L: {"name": "x", "run_as_user_id": d["users"]["admin"]}, (422,)),
    ("POST", "/api-hub/clients/{client_id}/keys", lambda d, L: {"scopes": []}, (404,)),
    ("DELETE", "/api-hub/keys/{key_id}", None, (404,)),
    ("POST", "/api-hub/webhooks", lambda d, L: {"event_code": "x", "target_url": "https://x.invalid", "client_id": d["client_id"]}, (422,)),
]


@pytest.mark.parametrize("method,path,body,expected", WRITES, ids=[f"{m} {p}" for m, p, _, _ in WRITES])
async def test_cannot_write_into_demo(client, acme_admin, demo, ledger, method, path, body, expected):
    r = await client.request(method, path.format(**demo), headers=acme_admin, json=body(demo, ledger) if body else None)
    assert r.status_code in expected, (r.status_code, r.text)


async def test_demo_state_unchanged_after_acme_write_attempts(client, admin, accountant, demo):
    j = (await client.get(f"/gl/journals/{demo['journal_id']}", headers=accountant)).json()
    assert j["name"] == "iso" and j["status"] == "PENDING_APPROVAL"
    u = (await client.get(f"/admin/users/{demo['users']['gl.accountant']}", headers=admin)).json()
    assert u["status"] == "ACTIVE" and [r["code"] for r in u["roles"]] == ["GL_ACCOUNTANT"]
    k = (await client.get("/api-hub/clients", headers=admin, params={"limit": 500})).json()
    key = next(k2 for c in k["items"] for k2 in c["keys"] if k2["id"] == demo["key_id"])
    assert key["revoked_at"] is None


async def test_acme_cannot_delegate_own_task_to_demo_user(client, acme_admin, seeded, login):
    """Delegation target is resolved under RLS: a DEMO user id is 'not found' for ACME."""
    acme_mgr = await login("ACME", "gl.manager")
    acme_acc = await login("ACME", "gl.accountant")
    led = (await client.get("/gl/ledgers", headers=acme_acc)).json()["items"][0]
    periods = (await client.get(f"/gl/ledgers/{led['id']}/periods", headers=acme_acc)).json()["items"]
    led["open_period"] = next(p for p in periods if p["status"] == "OPEN")
    j = (await client.post("/gl/journals", headers=acme_acc, json=journal_body(led, 20000))).json()
    await client.post(f"/gl/journals/{j['id']}/submit", headers=acme_acc)
    t = next(t for t in (await client.get("/wf/tasks/mine", headers=acme_mgr)).json()["items"] if t["entity_id"] == j["id"])
    r = await client.post(f"/wf/tasks/{t['id']}/delegate", headers=acme_mgr, json={"user_id": seeded["DEMO"]["users"]["gl.manager"]})
    assert r.status_code == 422


async def test_api_key_of_demo_cannot_reach_acme(client, admin, acme_admin, seeded):
    cl = (await client.post("/api-hub/clients", headers=admin, json={"name": uniq(), "run_as_user_id": seeded["DEMO"]["users"]["admin"]})).json()
    key = (await client.post(f"/api-hub/clients/{cl['id']}/keys", headers=admin, json={"scopes": ["gl.journal.view", "admin.user.manage"]})).json()["key"]
    users = (await client.get("/admin/users", headers={"X-API-Key": key})).json()["items"]
    acme_ids = {u["id"] for u in (await client.get("/admin/users", headers=acme_admin)).json()["items"]}
    assert users and not ({u["id"] for u in users} & acme_ids)


async def test_cannot_create_ledger_referencing_demo_structure(client, acme_admin, demo):
    """Regression: ledgers cannot reference another tenant's structure/calendar (FK checks bypass RLS; fixed during this run)."""
    r = await client.post("/gl/ledgers", headers=acme_admin, json={
        "code": uniq("X"), "name": "x", "coa_structure_id": demo["structure_id"], "calendar_id": demo["calendar_id"],
        "currency_code": "USD"})
    assert r.status_code in (404, 422), (r.status_code, r.text)


# ---------------------------------------------------------------- SQL level
async def _rls_tables(conn) -> list[str]:
    rows = await conn.fetch("""SELECT n.nspname || '.' || c.relname AS t FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                               WHERE n.nspname IN ('fnd','sec','wf','ntf','api','imp','gl') AND c.relkind IN ('r','p')
                                 AND c.relrowsecurity
                                 AND EXISTS (SELECT 1 FROM pg_attribute a WHERE a.attrelid = c.oid AND a.attname = 'tenant_id')
                               ORDER BY 1""")
    return [r["t"] for r in rows]


async def test_sql_role_is_not_privileged(demo):
    conn = await asyncpg.connect(dsn())
    try:
        row = await conn.fetchrow("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user")
        current = await conn.fetchval("SELECT current_user")
        assert current == "erp_app_login" and not row["rolsuper"] and not row["rolbypassrls"]
    finally:
        await conn.close()


async def test_sql_without_tenant_context_sees_zero_rows(demo):
    async with app_sql(None, None, all_ledgers=True) as conn:
        tables = await _rls_tables(conn)
        assert len(tables) >= 40
        counts = {t: await conn.fetchval(f"SELECT count(*) FROM {t}") for t in tables}
    assert all(v == 0 for v in counts.values()), {t: v for t, v in counts.items() if v}


async def test_sql_with_demo_context_sees_data_but_acme_context_sees_no_demo_rows(demo, seeded):
    async with app_sql(demo["tenant_id"]) as conn:
        assert await conn.fetchval("SELECT count(*) FROM gl.journal_header") > 0
    async with app_sql(seeded["ACME"]["tenant_id"]) as conn:
        for t in await _rls_tables(conn):
            n = await conn.fetchval(f"SELECT count(*) FROM {t} WHERE tenant_id = $1::uuid", demo["tenant_id"])
            assert n == 0, t


async def test_sql_cannot_insert_or_update_other_tenant_rows(demo, seeded):
    async with app_sql(seeded["ACME"]["tenant_id"]) as conn:
        with pytest.raises(asyncpg.InsufficientPrivilegeError):   # WITH CHECK violation
            await conn.execute("INSERT INTO fnd.lookup_type (tenant_id, code, name) VALUES ($1::uuid, 'HACK', 'x')", demo["tenant_id"])
    async with app_sql(seeded["ACME"]["tenant_id"]) as conn:
        n = await conn.execute("UPDATE gl.journal_header SET name = 'pwned' WHERE id = $1::uuid", demo["journal_id"])
        assert n == "UPDATE 0"
        n = await conn.execute("DELETE FROM sec.app_user WHERE id = $1::uuid", demo["users"]["admin"])
        assert n == "DELETE 0"


async def test_sql_audit_default_partition_not_directly_readable(demo):
    async with app_sql(None) as conn:
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await conn.fetchval("SELECT count(*) FROM fnd.audit_log_default")


CHILD_TABLES = ("sec.password_history", "sec.refresh_token", "api.key", "sec.user_role", "sec.role_privilege",
                "sec.role_inheritance", "imp.job_row", "api.webhook_delivery")


async def test_sql_tenant_child_tables_without_tenant_context_are_empty(demo):
    """Tables without tenant_id (password hashes, token hashes, grants, import rows) are isolated via their parent
    (regression for migration 006)."""
    async with app_sql(None, None) as conn:
        leaks = {t: await conn.fetchval(f"SELECT count(*) FROM {t}") for t in CHILD_TABLES}
    assert all(v == 0 for v in leaks.values()), leaks
    async with app_sql(demo["tenant_id"]) as conn:
        assert await conn.fetchval("SELECT count(*) FROM sec.password_history") > 0


# ---------------------------------------------------------------- ledger data-access security
@pytest.fixture(scope="module")
async def second_ledger(client, admin, ledger):
    """A DEMO ledger the accountant has NOT been granted (admin has gl.all_ledgers)."""
    r = await client.post("/gl/ledgers", headers=admin, json={
        "code": uniq("L2_"), "name": "second", "coa_structure_id": ledger["coa_structure_id"],
        "calendar_id": ledger["calendar_id"], "currency_code": "USD"})
    assert r.status_code == 201, r.text
    led = r.json()
    p = ledger["open_period"]
    assert (await client.post(f"/gl/ledgers/{led['id']}/periods/{p['id']}/open", headers=admin)).status_code == 200
    led["open_period"] = p
    j = (await client.post("/gl/journals", headers=admin, json=journal_body(led, 123, name="secret"))).json()
    await client.post(f"/gl/journals/{j['id']}/submit", headers=admin)
    assert (await client.post(f"/gl/journals/{j['id']}/post", headers=admin)).status_code == 200
    led["journal_id"] = j["id"]
    return led


async def test_ledger_access_hides_ungranted_ledger_in_api(client, accountant, manager, second_ledger):
    L = second_ledger
    assert L["id"] not in {x["id"] for x in (await client.get("/gl/ledgers", headers=accountant)).json()["items"]}
    assert L["id"] in {x["id"] for x in (await client.get("/gl/ledgers", headers=manager)).json()["items"]}   # all_ledgers
    assert (await client.get("/gl/journals", headers=accountant, params={"ledger_id": L["id"]})).json()["total"] == 0
    assert L["journal_id"] not in (await client.get("/gl/journals", headers=accountant, params={"limit": 500})).text
    assert (await client.get(f"/gl/journals/{L['journal_id']}", headers=accountant)).status_code == 404
    r = await client.get("/gl/trial-balance", headers=accountant, params={"ledger_id": L["id"], "period_id": L["open_period"]["id"]})
    assert r.status_code == 403 and err(r) == "LEDGER_ACCESS_DENIED"
    r = await client.post("/gl/journals", headers=accountant, json=journal_body(L, 5))
    assert r.status_code == 403 and err(r) == "LEDGER_ACCESS_DENIED"


async def test_get_ungranted_ledger_by_id_is_hidden(client, accountant, second_ledger):
    """Regression: GET-by-id of an ungranted ledger was 200 (fixed during this run)."""
    assert (await client.get(f"/gl/ledgers/{second_ledger['id']}", headers=accountant)).status_code in (403, 404)


async def test_ledger_access_policy_in_sql(seeded, second_ledger, demo):
    acc = seeded["DEMO"]["users"]["gl.accountant"]
    async with app_sql(demo["tenant_id"], acc, all_ledgers=False) as conn:
        assert await conn.fetchval("SELECT count(*) FROM gl.journal_header WHERE ledger_id = $1::uuid", second_ledger["id"]) == 0
        assert await conn.fetchval("SELECT count(*) FROM gl.balance WHERE ledger_id = $1::uuid", second_ledger["id"]) == 0
        assert await conn.fetchval("SELECT count(*) FROM gl.journal_header WHERE ledger_id = $1::uuid", demo["ledger_id"]) > 0
    async with app_sql(demo["tenant_id"], acc, all_ledgers=True) as conn:
        assert await conn.fetchval("SELECT count(*) FROM gl.journal_header WHERE ledger_id = $1::uuid", second_ledger["id"]) == 1


async def test_ledger_access_policy_covers_journal_lines(seeded, second_ledger, demo):
    """Regression: gl.journal_line respects ledger data access (fixed by migration 007)."""
    acc = seeded["DEMO"]["users"]["gl.accountant"]
    async with app_sql(demo["tenant_id"], acc, all_ledgers=False) as conn:
        n = await conn.fetchval("SELECT count(*) FROM gl.journal_line WHERE header_id = $1::uuid", second_ledger["journal_id"])
    assert n == 0


async def test_posted_line_trigger_holds_for_ungranted_ledger(seeded, second_ledger, demo):
    """Regression: posted-line guard holds when the header is hidden by ledger_access (fixed by migration 007)."""
    acc = seeded["DEMO"]["users"]["gl.accountant"]
    async with app_sql(demo["tenant_id"], acc, all_ledgers=False) as conn:
        try:
            res = await conn.execute("UPDATE gl.journal_line SET description = 'tampered' WHERE header_id = $1::uuid",
                                     second_ledger["journal_id"])
        except asyncpg.PostgresError:
            res = "blocked"
    assert res in ("blocked", "UPDATE 0"), res
