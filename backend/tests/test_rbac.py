"""Authorization: privilege checks per endpoint group, role inheritance, API key scopes."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from tests.conftest import journal_body
from tests.helpers import err, make_user, role_map, uniq

Z = str(uuid.uuid4())   # any id: the privilege check must fire before the lookup

# (method, path, json, privilege that is required)
PRIVILEGED = [
    ("GET", "/admin/users", None, "admin.user.manage"),
    ("POST", "/admin/users", {"username": "x.y", "email": "x@y.example", "display_name": "x"}, "admin.user.manage"),
    ("GET", f"/admin/users/{Z}", None, "admin.user.manage"),
    ("POST", f"/admin/users/{Z}/lock", None, "admin.user.manage"),
    ("POST", f"/admin/users/{Z}/unlock", None, "admin.user.manage"),
    ("POST", f"/admin/users/{Z}/reset-password", None, "admin.user.manage"),
    ("PUT", f"/admin/users/{Z}/roles", {"role_ids": []}, "admin.user.manage"),
    ("GET", "/admin/roles", None, "admin.role.manage"),
    ("POST", "/admin/roles", {"code": "HACK", "name": "x"}, "admin.role.manage"),
    ("PUT", f"/admin/roles/{Z}/privileges", {"privilege_codes": []}, "admin.role.manage"),
    ("GET", "/admin/privileges", None, "admin.role.manage"),
    ("GET", "/admin/audit", None, "admin.audit.view"),
    ("POST", "/flex/fields", {"entity_code": "gl.journal_header", "field_code": "x", "label": "x", "data_type": "TEXT"}, "fnd.flex.manage"),
    ("PATCH", f"/flex/fields/{Z}", {"label": "x"}, "fnd.flex.manage"),
    ("DELETE", f"/flex/fields/{Z}", None, "fnd.flex.manage"),
    ("POST", "/flex/kff/structures", {"code": "X", "name": "x"}, "fnd.flex.manage"),
    ("POST", f"/flex/kff/structures/{Z}/cross-validation-rules", {"name": "x", "error_message": "x"}, "fnd.flex.manage"),
    ("POST", f"/flex/kff/segments/{Z}/values", {"value": "99", "description": "x"}, "gl.coa.manage"),
    ("POST", f"/flex/kff/structures/{Z}/combinations", {"segments": ["01", "0000", "1000"]}, "gl.coa.manage"),
    ("POST", "/wf/definitions", {"code": "X", "name": "x", "entity_code": "gl.journal_header"}, "wf.definition.manage"),
    ("POST", f"/wf/versions/{Z}/activate", None, "wf.definition.manage"),
    ("POST", f"/wf/tasks/{Z}/approve", {}, "wf.task.act"),
    ("POST", f"/wf/tasks/{Z}/reject", {}, "wf.task.act"),
    ("POST", f"/wf/tasks/{Z}/delegate", {"user_id": Z}, "wf.task.act"),
    ("GET", "/ntf/templates", None, "ntf.manage"),
    ("POST", "/ntf/templates", {"code": "X", "channel_type": "IN_APP", "body": "x"}, "ntf.manage"),
    ("GET", "/ntf/rules", None, "ntf.manage"),
    ("GET", "/ntf/channels", None, "ntf.manage"),
    ("GET", "/api-hub/clients", None, "api.client.manage"),
    ("POST", "/api-hub/clients", {"name": "x", "run_as_user_id": Z}, "api.client.manage"),
    ("DELETE", f"/api-hub/keys/{Z}", None, "api.client.manage"),
    ("GET", "/api-hub/webhooks", None, "api.client.manage"),
    ("POST", "/orgs", {"org_type": "BRANCH", "code": "X", "name": "x"}, "fnd.org.manage"),
    ("PATCH", f"/orgs/{Z}", {"row_version": 1, "name": "x"}, "fnd.org.manage"),
    ("POST", "/lookups", {"code": "XX", "name": "x"}, "fnd.lookup.manage"),
    ("POST", "/lookups/XX/values", {"code": "A", "meaning": "a"}, "fnd.lookup.manage"),
    ("POST", "/gl/calendars", {"code": "X", "name": "x"}, "gl.ledger.manage"),
    ("POST", f"/gl/calendars/{Z}/periods/generate", {"fiscal_year": 2030}, "gl.ledger.manage"),
    ("POST", "/gl/ledgers", {"code": "X", "name": "x", "coa_structure_id": Z, "calendar_id": Z, "currency_code": "USD"}, "gl.ledger.manage"),
    ("POST", f"/gl/ledgers/{Z}/periods/{Z}/open", None, "gl.period.manage"),
    ("POST", f"/gl/ledgers/{Z}/periods/{Z}/close", None, "gl.period.manage"),
    ("POST", f"/gl/journals/{Z}/post", None, "gl.journal.post"),
    ("POST", f"/gl/journals/{Z}/reverse", {}, "gl.journal.post"),
]


@pytest.mark.parametrize("method,path,body,priv", PRIVILEGED, ids=[f"{m} {p.replace(Z, '{id}')}" for m, p, _, _ in PRIVILEGED])
async def test_accountant_gets_403_without_privilege(client, accountant, method, path, body, priv):
    r = await client.request(method, path, headers=accountant, json=body)
    assert r.status_code == 403, (r.status_code, r.text)
    assert err(r) == "FORBIDDEN"
    d = r.json()["error"]["details"]
    assert priv in (d.get("required") or d.get("required_any") or [])


@pytest.fixture(scope="module")
async def roleless(client, admin):
    return await make_user(client, admin, roles=())


GL_PRIVILEGED = [
    ("GET", "/gl/journals", None), ("GET", f"/gl/journals/{Z}", None), ("GET", "/gl/ledgers", None),
    ("GET", "/gl/calendars", None), ("GET", f"/gl/trial-balance?ledger_id={Z}&period_id={Z}", None),
    ("POST", "/gl/journals", {"ledger_id": Z, "accounting_date": "2027-01-01"}),
    ("POST", f"/gl/journals/{Z}/submit", None),
    ("GET", "/imports/templates", None), ("GET", "/imports", None),
]


@pytest.mark.parametrize("method,path,body", GL_PRIVILEGED, ids=[f"{m} {p.replace(Z, '{id}')}" for m, p, _ in GL_PRIVILEGED])
async def test_user_without_roles_gets_403(client, roleless, method, path, body):
    u = roleless
    r = await client.request(method, path, headers=u["headers"], json=body)
    assert r.status_code == 403, (r.status_code, r.text)


async def test_import_template_privilege_enforced(client, accountant):
    """imp.run alone is not enough: the template's own privilege (gl.coa.manage) is required."""
    r = await client.post("/imports", headers=accountant, data={"template_code": "GL_ACCOUNT_VALUES", "mode": "VALIDATE"},
                          files={"file": ("v.csv", b"segment_code,value,description\nACCOUNT,7777,x\n")})
    assert r.status_code == 403 and "gl.coa.manage" in r.json()["error"]["details"]["required"]


async def test_role_inheritance_grants_privileges(client, admin):
    child = (await client.post("/admin/roles", headers=admin, json={"code": uniq("CHILD_").upper(), "name": "child"})).json()
    r = await client.put(f"/admin/roles/{child['id']}/privileges", headers=admin, json={"privilege_codes": ["gl.journal.view", "admin.audit.view"]})
    assert r.status_code == 200
    mid = (await client.post("/admin/roles", headers=admin, json={"code": uniq("MID_").upper(), "name": "mid",
                                                                  "inherits_role_ids": [child["id"]]})).json()
    top = (await client.post("/admin/roles", headers=admin, json={"code": uniq("TOP_").upper(), "name": "top",
                                                                  "inherits_role_ids": [mid["id"]]})).json()
    assert [x["id"] for x in top["inherits"]] == [mid["id"]]
    u = await make_user(client, admin)
    r = await client.put(f"/admin/users/{u['id']}/roles", headers=admin, json={"role_ids": [top["id"]]})
    assert r.status_code == 200
    me = (await client.get("/auth/me", headers=u["headers"])).json()
    assert {"gl.journal.view", "admin.audit.view"} <= set(me["privileges"])
    assert (await client.get("/gl/journals", headers=u["headers"])).status_code == 200
    assert (await client.get("/admin/audit", headers=u["headers"])).status_code == 200
    assert (await client.get("/admin/users", headers=u["headers"])).status_code == 403
    # cycle child -> top is rejected
    r = await client.patch(f"/admin/roles/{child['id']}", headers=admin, json={"inherits_role_ids": [top["id"]]})
    assert r.status_code == 422
    # removing the inheritance removes the privilege immediately (privileges are computed per request)
    await client.patch(f"/admin/roles/{mid['id']}", headers=admin, json={"inherits_role_ids": []})
    assert (await client.get("/gl/journals", headers=u["headers"])).status_code == 403


async def test_role_privilege_change_takes_effect_without_relogin(client, admin):
    role = (await client.post("/admin/roles", headers=admin, json={"code": uniq("R_").upper(), "name": "r"})).json()
    u = await make_user(client, admin)
    await client.put(f"/admin/users/{u['id']}/roles", headers=admin, json={"role_ids": [role["id"]]})
    assert (await client.get("/orgs", headers=u["headers"])).status_code == 200    # any authenticated user
    r = await client.post("/orgs", headers=u["headers"], json={"org_type": "BRANCH", "code": uniq("B"), "name": "b"})
    assert r.status_code == 403
    await client.put(f"/admin/roles/{role['id']}/privileges", headers=admin, json={"privilege_codes": ["fnd.org.manage"]})
    r = await client.post("/orgs", headers=u["headers"], json={"org_type": "BRANCH", "code": uniq("B"), "name": "b"})
    assert r.status_code == 201, r.text


async def test_unknown_privilege_code_rejected(client, admin):
    role = (await client.post("/admin/roles", headers=admin, json={"code": uniq("R_").upper(), "name": "r"})).json()
    r = await client.put(f"/admin/roles/{role['id']}/privileges", headers=admin, json={"privilege_codes": ["god.mode"]})
    assert r.status_code == 422


# ---------------------------------------------------------------- API keys
async def _client_and_key(client, admin, run_as: str, scopes: list[str], **kw) -> tuple[dict, dict]:
    body = {"name": uniq("cli-"), "run_as_user_id": run_as}
    if "allowed_ips" in kw:
        body["allowed_ips"] = kw.pop("allowed_ips")
    cl = (await client.post("/api-hub/clients", headers=admin, json=body)).json()
    k = await client.post(f"/api-hub/clients/{cl['id']}/keys", headers=admin, json={"scopes": scopes, **kw})
    assert k.status_code == 201, k.text
    return cl, k.json()


async def test_api_key_scope_restricts_and_cannot_exceed_run_as_user(client, admin, seeded, ledger):
    _, k = await _client_and_key(client, admin, seeded["DEMO"]["users"]["gl.accountant"],
                                 ["gl.journal.view", "gl.journal.create", "admin.user.manage"])
    h = {"X-API-Key": k["key"]}
    assert k["key"].startswith(f"erp_{k['key_prefix']}_")
    me = (await client.get("/auth/me", headers=h)).json()
    assert set(me["privileges"]) == {"gl.journal.view", "gl.journal.create"}   # intersection with run-as user
    assert (await client.get("/gl/journals", headers=h)).status_code == 200
    assert (await client.get("/admin/users", headers=h)).status_code == 403     # scoped but run-as user lacks it
    r = await client.post("/gl/journals", headers=h, json=journal_body(ledger, 3))
    assert r.status_code == 201, r.text
    assert (await client.post(f"/gl/journals/{r.json()['id']}/post", headers=h)).status_code == 403


async def test_api_key_empty_scope_has_no_privileges(client, admin, seeded):
    _, k = await _client_and_key(client, admin, seeded["DEMO"]["users"]["admin"], [])
    assert (await client.get("/gl/journals", headers={"X-API-Key": k["key"]})).status_code == 403


async def test_api_key_cannot_change_password(client, admin, seeded):
    _, k = await _client_and_key(client, admin, seeded["DEMO"]["users"]["admin"], ["gl.journal.view"])
    r = await client.post("/auth/change-password", headers={"X-API-Key": k["key"]},
                          json={"current_password": "x", "new_password": "Whatever#Passw0rd1"})
    assert r.status_code == 403


async def test_revoked_api_key_rejected(client, admin, seeded):
    _, k = await _client_and_key(client, admin, seeded["DEMO"]["users"]["admin"], ["gl.journal.view"])
    h = {"X-API-Key": k["key"]}
    assert (await client.get("/gl/journals", headers=h)).status_code == 200
    assert (await client.delete(f"/api-hub/keys/{k['id']}", headers=admin)).status_code == 204
    r = await client.get("/gl/journals", headers=h)
    assert r.status_code == 401 and err(r) == "INVALID_API_KEY"
    assert (await client.delete(f"/api-hub/keys/{k['id']}", headers=admin)).status_code == 404


async def test_expired_api_key_rejected(client, admin, seeded):
    past = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
    _, k = await _client_and_key(client, admin, seeded["DEMO"]["users"]["admin"], ["gl.journal.view"], expires_at=past)
    r = await client.get("/gl/journals", headers={"X-API-Key": k["key"]})
    assert r.status_code == 401 and err(r) == "INVALID_API_KEY"
    future = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
    _, k2 = await _client_and_key(client, admin, seeded["DEMO"]["users"]["admin"], ["gl.journal.view"], expires_at=future)
    assert (await client.get("/gl/journals", headers={"X-API-Key": k2["key"]})).status_code == 200


async def test_api_key_ip_allow_list(client, admin, seeded):
    _, k = await _client_and_key(client, admin, seeded["DEMO"]["users"]["admin"], ["gl.journal.view"], allowed_ips=["10.0.0.0/8"])
    r = await client.get("/gl/journals", headers={"X-API-Key": k["key"]})
    assert r.status_code == 403 and err(r) == "IP_NOT_ALLOWED"


@pytest.mark.parametrize("key", ["garbage", "erp_short_x", "erp_abcdefgh_wrongsecret", "xyz_abcdefgh_secret"])
async def test_malformed_or_unknown_api_key(client, key):
    r = await client.get("/gl/journals", headers={"X-API-Key": key})
    assert r.status_code == 401 and err(r) == "INVALID_API_KEY"


async def test_api_key_of_locked_run_as_user_rejected(client, admin):
    u = await make_user(client, admin, roles=["GL_ACCOUNTANT"])
    _, k = await _client_and_key(client, admin, u["id"], ["gl.journal.view"])
    assert (await client.get("/gl/journals", headers={"X-API-Key": k["key"]})).status_code == 200
    await client.post(f"/admin/users/{u['id']}/lock", headers=admin)
    assert (await client.get("/gl/journals", headers={"X-API-Key": k["key"]})).status_code == 401


async def test_unknown_scope_rejected(client, admin, seeded):
    cl = (await client.post("/api-hub/clients", headers=admin, json={"name": uniq(), "run_as_user_id": seeded["DEMO"]["users"]["admin"]})).json()
    r = await client.post(f"/api-hub/clients/{cl['id']}/keys", headers=admin, json={"scopes": ["root"]})
    assert r.status_code == 422


async def test_key_secret_not_listed(client, admin, seeded):
    _, k = await _client_and_key(client, admin, seeded["DEMO"]["users"]["admin"], ["gl.journal.view"])
    listing = (await client.get("/api-hub/clients", headers=admin, params={"limit": 500})).text
    assert k["key"] not in listing and "key_hash" not in listing


async def test_role_map_has_seeded_roles(client, admin):
    assert {"SYSADMIN", "GL_ACCOUNTANT", "GL_MANAGER"} <= set(await role_map(client, admin))
