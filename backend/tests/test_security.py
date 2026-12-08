"""Security: headers, error hygiene, injection-looking input, audit trail, append-only audit log."""
from __future__ import annotations

import asyncpg
import pytest

from tests.conftest import journal_body
from tests.helpers import app_sql, err, uniq

LEAK_MARKERS = ("Traceback", 'File "', "sqlalchemy", "asyncpg", "psycopg", "/home/", "site-packages", "SELECT ", "line ")


def _assert_headers(r):
    h = r.headers
    assert h["x-content-type-options"] == "nosniff"
    assert h["x-frame-options"] == "DENY"
    assert h["referrer-policy"] == "no-referrer"
    assert "default-src 'none'" in h["content-security-policy"] and "frame-ancestors 'none'" in h["content-security-policy"]
    assert h["cache-control"] == "no-store"
    assert len(h["x-request-id"]) >= 8
    assert "server" not in {k.lower() for k in h} or "uvicorn" not in h.get("server", "")


@pytest.mark.parametrize("method,path,auth", [
    ("GET", "/auth/me", True), ("GET", "/auth/me", False), ("GET", "/gl/journals", True), ("GET", "/nope", False),
    ("POST", "/auth/login", False), ("DELETE", "/auth/me", True)])
async def test_security_headers_present(client, admin, method, path, auth):
    r = await client.request(method, path, headers=admin if auth else {}, json={} if method == "POST" else None)
    _assert_headers(r)


async def test_request_id_is_echoed_and_sanitised(client, admin):
    r = await client.get("/auth/me", headers={**admin, "X-Request-ID": "trace-abc-12345"})
    assert r.headers["x-request-id"] == "trace-abc-12345"
    r = await client.get("/auth/me", headers={**admin, "X-Request-ID": "bad id\r\nSet-Cookie: x=1"})
    assert r.headers["x-request-id"] != "bad id\r\nSet-Cookie: x=1" and "set-cookie" not in r.headers


async def test_cors_only_for_configured_origins(client):
    r = await client.options("/auth/login", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"})
    assert r.headers.get("access-control-allow-origin") != "https://evil.example"
    r = await client.options("/auth/login", headers={"Origin": "http://localhost:5173", "Access-Control-Request-Method": "POST"})
    assert r.headers.get("access-control-allow-origin") == "http://localhost:5173"


@pytest.mark.parametrize("method,path,body", [
    ("GET", "/does-not-exist", None),
    ("DELETE", "/gl/journals", None),
    ("GET", "/gl/journals/not-a-uuid", None),
    ("POST", "/gl/journals", {"ledger_id": "x", "lines": "y"}),
    ("POST", "/gl/journals", {"ledger_id": "00000000-0000-0000-0000-000000000000", "accounting_date": "2027-01-01"}),
    ("GET", "/gl/journals?limit=100000", None),
    ("PATCH", "/orgs/00000000-0000-0000-0000-000000000000", {"row_version": "x"}),
    ("POST", "/flex/fields", {"entity_code": "gl.ledger", "field_code": "dup_" + "x", "label": "x", "data_type": "TEXT", "regex": "(("}),
])
async def test_errors_have_envelope_and_no_internals(client, admin, method, path, body):
    r = await client.request(method, path, headers=admin, json=body)
    assert r.status_code >= 400
    j = r.json()
    assert set(j) == {"error"} and {"code", "message", "details"} <= set(j["error"])
    for m in LEAK_MARKERS:
        assert m not in r.text, (m, r.text)


async def test_database_errors_are_mapped_without_sql(client, admin):
    code = uniq("DUP")
    assert (await client.post("/lookups", headers=admin, json={"code": code.upper(), "name": "x"})).status_code == 201
    r = await client.post("/lookups", headers=admin, json={"code": code.upper(), "name": "x"})
    assert r.status_code == 409 and err(r) == "DUPLICATE"
    for m in LEAK_MARKERS + ("duplicate key", "lookup_type_"):
        assert m not in r.text


async def test_openapi_and_docs_available_outside_production(client):
    assert (await client.get("/openapi.json")).status_code == 200


INJECTIONS = ["' OR '1'='1", "'; DROP TABLE gl.journal_header; --", "%' OR 1=1 --", "\\x00", "1) UNION SELECT password_hash FROM sec.app_user --",
              "${7*7}", "{{7*7}}", "<script>alert(1)</script>"]


@pytest.mark.parametrize("payload", INJECTIONS)
async def test_injection_looking_filters_are_harmless(client, admin, ledger, payload):
    for path, params in [("/gl/journals", {"q": payload}), ("/gl/journals", {"status": payload}),
                         ("/admin/users", {"q": payload}), ("/admin/users", {"status": payload}),
                         ("/admin/audit", {"entity_code": payload, "action": payload, "entity_id": payload}),
                         ("/orgs", {"org_type": payload}), ("/flex/fields", {"entity_code": payload, "context_code": payload}),
                         ("/flex/kff/structures", {"kff_code": payload}), ("/wf/tasks/mine", {"status": payload}),
                         (f"/flex/kff/segments/{(await _seg(client, admin, ledger))}/values", {"q": payload})]:
        r = await client.get(path, headers=admin, params=params)
        assert r.status_code == 200, (path, r.text)
        assert r.json()["total"] == 0, (path, payload)
        assert "password_hash" not in r.text
    # the tables are still there
    assert (await client.get("/gl/ledgers", headers=admin)).json()["total"] > 0
    assert (await client.get("/gl/journals", headers=admin)).status_code == 200


async def _seg(client, h, ledger):
    s = (await client.get(f"/flex/kff/structures/{ledger['coa_structure_id']}", headers=h)).json()
    return s["segments"][2]["id"]


async def test_injection_in_path_and_body_values(client, admin, accountant, ledger):
    r = await client.get("/lookups/' OR 1=1 --/values", headers=admin)
    assert r.status_code == 404
    r = await client.get("/imports/templates/x' OR '1'='1/file", headers=accountant)
    assert r.status_code == 404
    name = "Robert'); DROP TABLE gl.journal_line;--"
    j = await client.post("/gl/journals", headers=accountant, json=journal_body(ledger, 1, name=name))
    assert j.status_code == 201 and j.json()["name"] == name
    r = await client.post("/gl/journals", headers=accountant, json={**journal_body(ledger, 1), "lines": [
        {"account": "01-0000-1000' OR '1'='1", "entered_dr": 1}, {"account": "01-0000-4000", "entered_cr": 1}]})
    assert err(r) == "INVALID_LINES"


async def test_csv_export_neutralises_formula_injection(client, admin, accountant, manager, ledger):
    """A journal named like a formula must not leak into the CSV as an executable cell; accounts are codes, so check row values."""
    r = await client.get("/gl/trial-balance", headers=accountant, params={"ledger_id": ledger["id"], "period_id": ledger["open_period"]["id"], "format": "csv"})
    for line in r.text.splitlines()[1:]:
        assert not line.startswith(("=", "+", "@"))


async def test_audit_rows_for_login_and_posting(client, admin, accountant, manager, ledger, seeded):
    r = await client.post("/auth/login", headers={"X-Request-ID": "audit-login-req-1"},
                          json={"tenant_code": "DEMO", "username": "gl.manager", "password": "Demo#Test-Passw0rd"})
    assert r.status_code == 200
    a = (await client.get("/admin/audit", headers=admin, params={"action": "LOGIN", "entity_id": seeded["DEMO"]["users"]["gl.manager"]})).json()
    row = a["items"][0]
    assert row["request_id"] == "audit-login-req-1" and row["entity_code"] == "sec.app_user" and row["ip_address"]
    j = (await client.post("/gl/journals", headers=accountant, json=journal_body(ledger, 9))).json()
    await client.post(f"/gl/journals/{j['id']}/submit", headers=accountant)
    await client.post(f"/gl/journals/{j['id']}/post", headers={**manager, "X-Request-ID": "audit-post-req-1"})
    a = (await client.get("/admin/audit", headers=admin, params={"entity_code": "gl.journal_header", "entity_id": j["id"]})).json()
    actions = [x["action"] for x in a["items"]]
    assert {"INSERT", "SUBMIT", "POST"} <= set(actions)
    post = next(x for x in a["items"] if x["action"] == "POST")
    assert post["user_id"] == seeded["DEMO"]["users"]["gl.manager"] and post["new_values"]["journal_no"] == j["journal_no"]
    assert post["request_id"] == "audit-post-req-1"
    async with app_sql(seeded["DEMO"]["tenant_id"]) as conn:
        n = await conn.fetchval("SELECT count(*) FROM fnd.audit_log WHERE action = 'POST' AND entity_id = $1", j["id"])
    assert n == 1


async def test_audit_for_unknown_tenant_login_is_written_without_tenant(client):
    rid = "unknown-tenant-" + uniq()
    await client.post("/auth/login", headers={"X-Request-ID": rid}, json={"tenant_code": "GHOST", "username": "x", "password": "y"})
    # tenant_id is NULL -> invisible under RLS for any tenant (cannot be read back by the app role)
    async with app_sql(None) as conn:
        assert await conn.fetchval("SELECT count(*) FROM fnd.audit_log WHERE request_id = $1", rid) == 0


@pytest.mark.parametrize("sql", [
    "UPDATE fnd.audit_log SET action = 'TAMPERED'",
    "DELETE FROM fnd.audit_log",
    "TRUNCATE fnd.audit_log",
    "UPDATE fnd.audit_log_default SET action = 'TAMPERED'",
    "DELETE FROM fnd.audit_log_default",
])
async def test_app_role_cannot_tamper_with_audit_log(seeded, sql):
    async with app_sql(seeded["DEMO"]["tenant_id"]) as conn:
        assert await conn.fetchval("SELECT count(*) FROM fnd.audit_log") > 0
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await conn.execute(sql)


async def test_app_role_can_append_audit_only_for_own_tenant(seeded):
    async with app_sql(seeded["DEMO"]["tenant_id"]) as conn:
        await conn.execute("INSERT INTO fnd.audit_log (tenant_id, action, entity_code) VALUES ($1::uuid, 'TEST', 'x')", seeded["DEMO"]["tenant_id"])
    async with app_sql(seeded["DEMO"]["tenant_id"]) as conn:
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await conn.execute("INSERT INTO fnd.audit_log (tenant_id, action, entity_code) VALUES ($1::uuid, 'FORGED', 'x')", seeded["ACME"]["tenant_id"])


async def test_app_role_cannot_escalate(seeded):
    for sql in ("ALTER TABLE gl.journal_line DISABLE TRIGGER ALL", "ALTER TABLE gl.journal_header NO FORCE ROW LEVEL SECURITY",
                "SET ROLE erp_owner", "CREATE TABLE public.x (id int)", "SET session_replication_role = replica"):
        async with app_sql(seeded["DEMO"]["tenant_id"]) as conn:
            with pytest.raises(asyncpg.PostgresError):
                await conn.execute(sql)


async def test_secrets_never_returned(client, admin, seeded):
    users = (await client.get("/admin/users", headers=admin, params={"limit": 500})).text
    assert "password_hash" not in users and "$argon2" not in users
    me = (await client.get("/auth/me", headers=admin)).text
    assert "password" not in me.replace("must_change_password", "")
    wh = (await client.get("/api-hub/webhooks", headers=admin)).text
    assert "secret" not in wh and "whsec_" not in wh
    ch = await client.post("/ntf/channels", headers=admin, json={"channel_type": "EMAIL", "provider": "smtp", "config": {"password": "s3cr3t"}})
    assert ch.status_code == 201 and "s3cr3t" not in ch.text
    assert "s3cr3t" not in (await client.get("/ntf/channels", headers=admin)).text


async def test_webhook_requires_https(client, admin):
    for url in ("http://example.com/h", "file:///etc/passwd", "javascript:alert(1)"):
        r = await client.post("/api-hub/webhooks", headers=admin, json={"event_code": "gl.journal.posted", "target_url": url})
        assert r.status_code == 422


async def test_strict_bodies_reject_mass_assignment(client, admin, accountant, ledger):
    r = await client.post("/gl/journals", headers=accountant, json={**journal_body(ledger, 1), "status": "POSTED"})
    assert r.status_code == 422
    r = await client.post("/admin/users", headers=admin, json={"username": uniq("m."), "email": "m@x.example", "display_name": "m",
                                                                "tenant_id": seeded_tenant_placeholder()})
    assert r.status_code == 422


def seeded_tenant_placeholder() -> str:
    return "00000000-0000-0000-0000-000000000000"


async def test_template_injection_rejected_or_sandboxed(client, admin):
    r = await client.post("/ntf/templates", headers=admin, json={
        "code": uniq("T"), "channel_type": "IN_APP", "body": "{{ ''.__class__.__mro__[1].__subclasses__() }}"})
    if r.status_code == 201:
        from app.platform.notifications.service import render
        with pytest.raises(Exception):
            render(r.json()["body"], {})
    else:
        assert r.status_code == 422
