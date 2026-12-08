"""Authentication: login, lockout, refresh rotation, logout, password policy, JWT validation."""
from __future__ import annotations

import base64
import json
import os
from datetime import datetime, timedelta, timezone

import jwt
import pytest

from tests.helpers import STRONG, STRONG2, app_sql, err, login_raw, make_user, uniq

SECRET = os.environ["ERP_JWT_SECRET"]


async def test_login_ok_returns_tokens_and_user(client):
    r = await login_raw(client, "DEMO", "gl.accountant", "Demo#Test-Passw0rd")
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["access_token"] and b["refresh_token"] and b["expires_in"] == 900
    assert b["token_type"] == "bearer"
    assert b["user"]["username"] == "gl.accountant"
    assert "gl.journal.create" in b["user"]["privileges"]
    assert "password_hash" not in json.dumps(b)


async def test_login_bad_password_and_unknown_tenant_and_user_are_indistinguishable(client):
    bad_pw = await login_raw(client, "DEMO", "gl.accountant", "wrong-password")
    unknown_tenant = await login_raw(client, "NOPE", "gl.accountant", "Demo#Test-Passw0rd")
    unknown_user = await login_raw(client, "DEMO", "nobody", "Demo#Test-Passw0rd")
    for r in (bad_pw, unknown_tenant, unknown_user):
        assert r.status_code == 401
        assert r.json()["error"]["code"] == "INVALID_CREDENTIALS"
    assert bad_pw.json()["error"]["message"] == unknown_tenant.json()["error"]["message"] == unknown_user.json()["error"]["message"]


async def test_login_validation_rejects_extra_fields(client):
    r = await client.post("/auth/login", json={"tenant_code": "DEMO", "username": "admin", "password": "x", "admin": True})
    assert r.status_code == 422 and err(r) == "VALIDATION_ERROR"


async def test_lockout_after_threshold_then_admin_unlock(client, admin):
    u = await make_user(client, admin, roles=["GL_ACCOUNTANT"])
    for _ in range(4):
        r = await login_raw(client, "DEMO", u["username"], "bad-password-1")
        assert err(r) == "INVALID_CREDENTIALS"
    r = await login_raw(client, "DEMO", u["username"], "bad-password-1")   # 5th failure -> locked
    assert err(r) == "INVALID_CREDENTIALS"
    r = await login_raw(client, "DEMO", u["username"], u["password"])     # correct password now refused
    assert r.status_code == 401 and err(r) == "ACCOUNT_LOCKED"
    detail = (await client.get(f"/admin/users/{u['id']}", headers=admin)).json()
    assert detail["locked_until"] is not None
    r = await client.post(f"/admin/users/{u['id']}/unlock", headers=admin)
    assert r.status_code == 200 and r.json()["locked_until"] is None and r.json()["failed_logins"] == 0
    assert (await login_raw(client, "DEMO", u["username"], u["password"])).status_code == 200


async def test_lockout_expires_after_lockout_minutes(client, admin, seeded):
    u = await make_user(client, admin)
    for _ in range(5):
        await login_raw(client, "DEMO", u["username"], "bad-password-1")
    assert err(await login_raw(client, "DEMO", u["username"], u["password"])) == "ACCOUNT_LOCKED"
    # move the lock into the past (simulates lockout_minutes elapsing) directly in the DB as the app role
    import asyncpg
    from tests.helpers import dsn
    conn = await asyncpg.connect(dsn())
    try:
        async with conn.transaction():
            await conn.execute("SELECT set_config('app.tenant_id', $1, true)", seeded["DEMO"]["tenant_id"])
            await conn.execute("UPDATE sec.app_user SET locked_until = now() - interval '1 minute' WHERE id = $1::uuid", u["id"])
    finally:
        await conn.close()
    assert (await login_raw(client, "DEMO", u["username"], u["password"])).status_code == 200


async def test_admin_lock_blocks_login_and_existing_access_token(client, admin):
    u = await make_user(client, admin, roles=["GL_ACCOUNTANT"])
    assert (await client.get("/auth/me", headers=u["headers"])).status_code == 200
    r = await client.post(f"/admin/users/{u['id']}/lock", headers=admin)
    assert r.status_code == 200 and r.json()["status"] == "LOCKED"
    assert err(await login_raw(client, "DEMO", u["username"], u["password"])) == "ACCOUNT_LOCKED"
    r = await client.get("/auth/me", headers=u["headers"])
    assert r.status_code == 401
    # refresh token was revoked by the lock
    r = await client.post("/auth/refresh", json={"refresh_token": u["tokens"]["refresh_token"]})
    assert r.status_code == 401
    assert (await client.post(f"/admin/users/{u['id']}/unlock", headers=admin)).status_code == 200
    assert (await login_raw(client, "DEMO", u["username"], u["password"])).status_code == 200


async def test_refresh_rotation_and_reuse_revokes_family(client, admin):
    u = await make_user(client, admin)
    rt1 = u["tokens"]["refresh_token"]
    r2 = await client.post("/auth/refresh", json={"refresh_token": rt1})
    assert r2.status_code == 200, r2.text
    rt2 = r2.json()["refresh_token"]
    assert rt2 != rt1 and r2.json()["access_token"]
    # the new access token works
    assert (await client.get("/auth/me", headers={"Authorization": f"Bearer {r2.json()['access_token']}"})).status_code == 200
    # rotate again: rt3
    r3 = await client.post("/auth/refresh", json={"refresh_token": rt2})
    assert r3.status_code == 200
    rt3 = r3.json()["refresh_token"]
    # reuse of an already-rotated token -> 401 and the whole family (incl. rt3) is revoked
    reuse = await client.post("/auth/refresh", json={"refresh_token": rt1})
    assert reuse.status_code == 401 and err(reuse) == "INVALID_TOKEN"
    assert (await client.post("/auth/refresh", json={"refresh_token": rt3})).status_code == 401
    audit = (await client.get("/admin/audit", headers=admin, params={"action": "TOKEN_REUSE", "user_id": u["id"]})).json()
    assert audit["total"] >= 1


async def test_refresh_with_garbage_token(client):
    r = await client.post("/auth/refresh", json={"refresh_token": "x" * 40})
    assert r.status_code == 401 and err(r) == "INVALID_TOKEN"


async def test_logout_revokes_refresh_token(client, admin):
    u = await make_user(client, admin)
    rt = u["tokens"]["refresh_token"]
    r = await client.post("/auth/logout", json={"refresh_token": rt})
    assert r.status_code == 204
    assert (await client.post("/auth/refresh", json={"refresh_token": rt})).status_code == 401
    # logging out twice / with an unknown token is still 204 (no oracle)
    assert (await client.post("/auth/logout", json={"refresh_token": rt})).status_code == 204
    assert (await client.post("/auth/logout", json={"refresh_token": "y" * 40})).status_code == 204


async def test_change_password_policy_violations(client, admin):
    u = await make_user(client, admin)
    h = u["headers"]
    cases = ["Short#1a", "alllowercase#123", "ALLUPPERCASE#123", "NoDigitsHere#abc", "NoSymbols123abcD"]
    for pw in cases:
        r = await client.post("/auth/change-password", headers=h, json={"current_password": u["password"], "new_password": pw})
        assert r.status_code == 422 and err(r) == "PASSWORD_POLICY", (pw, r.text)
        assert r.json()["error"]["details"]["password"]
    r = await client.post("/auth/change-password", headers=h, json={"current_password": "wrong", "new_password": "An0ther#Passw0rd"})
    assert r.status_code == 422 and err(r) == "INVALID_CURRENT_PASSWORD"


async def test_change_password_history(client, admin):
    u = await make_user(client, admin)          # history: STRONG, STRONG2 (current)
    h = u["headers"]
    r = await client.post("/auth/change-password", headers=h, json={"current_password": STRONG2, "new_password": STRONG2})
    assert err(r) == "PASSWORD_REUSED"           # current password
    r = await client.post("/auth/change-password", headers=h, json={"current_password": STRONG2, "new_password": STRONG})
    assert err(r) == "PASSWORD_REUSED"           # previous password
    pw = STRONG2
    for i in range(3):
        new = f"Hist0ry#Passw0rd-{i}"
        r = await client.post("/auth/change-password", headers=h, json={"current_password": pw, "new_password": new})
        assert r.status_code == 204, r.text
        pw = new
        tok = await login_raw(client, "DEMO", u["username"], pw)
        h = {"Authorization": f"Bearer {tok.json()['access_token']}"}
    r = await client.post("/auth/change-password", headers=h, json={"current_password": pw, "new_password": STRONG})
    assert err(r) == "PASSWORD_REUSED"           # still within the last 5
    # old password no longer logs in, new one does
    assert (await login_raw(client, "DEMO", u["username"], STRONG2)).status_code == 401
    assert (await login_raw(client, "DEMO", u["username"], pw)).status_code == 200


async def test_change_password_revokes_other_sessions(client, admin):
    u = await make_user(client, admin)
    rt = u["tokens"]["refresh_token"]
    r = await client.post("/auth/change-password", headers=u["headers"],
                          json={"current_password": u["password"], "new_password": "Brand#New-Passw0rd"})
    assert r.status_code == 204
    assert (await client.post("/auth/refresh", json={"refresh_token": rt})).status_code == 401


async def test_password_change_required_gate(client, admin):
    u = await make_user(client, admin, roles=["GL_ACCOUNTANT"], activate=False)
    tok = await login_raw(client, "DEMO", u["username"], u["password"])
    assert tok.status_code == 200 and tok.json()["user"]["must_change_password"] is True
    h = {"Authorization": f"Bearer {tok.json()['access_token']}"}
    for path in ("/gl/journals", "/gl/ledgers", "/orgs", "/wf/tasks/mine", "/notifications/inbox", "/flex/entities"):
        r = await client.get(path, headers=h)
        assert r.status_code == 403 and err(r) == "PASSWORD_CHANGE_REQUIRED", path
    assert (await client.get("/auth/me", headers=h)).status_code == 200    # /auth/* stays reachable
    r = await client.post("/auth/change-password", headers=h, json={"current_password": u["password"], "new_password": STRONG2})
    assert r.status_code == 204
    # access token issued before the change keeps working and the flag is cleared
    assert (await client.get("/gl/journals", headers=h)).status_code == 200


async def test_admin_reset_password_sets_flag_and_revokes(client, admin):
    u = await make_user(client, admin, roles=["GL_ACCOUNTANT"])
    r = await client.post(f"/admin/users/{u['id']}/reset-password", headers=admin)
    temp = r.json()["temporary_password"]
    assert (await client.post("/auth/refresh", json={"refresh_token": u["tokens"]["refresh_token"]})).status_code == 401
    assert (await login_raw(client, "DEMO", u["username"], u["password"])).status_code == 401
    tok = await login_raw(client, "DEMO", u["username"], temp)
    assert tok.json()["user"]["must_change_password"] is True


async def test_password_max_age_forces_change(client, admin, seeded):
    u = await make_user(client, admin, roles=["GL_ACCOUNTANT"])
    import asyncpg
    from tests.helpers import dsn
    conn = await asyncpg.connect(dsn())
    try:
        async with conn.transaction():
            await conn.execute("SELECT set_config('app.tenant_id', $1, true)", seeded["DEMO"]["tenant_id"])
            await conn.execute("UPDATE sec.app_user SET password_changed_at = now() - interval '200 days' WHERE id = $1::uuid", u["id"])
    finally:
        await conn.close()
    tok = await login_raw(client, "DEMO", u["username"], u["password"])
    assert tok.json()["user"]["must_change_password"] is True
    h = {"Authorization": f"Bearer {tok.json()['access_token']}"}
    assert err(await client.get("/gl/journals", headers=h)) == "PASSWORD_CHANGE_REQUIRED"


async def test_disabled_user_cannot_login_and_token_is_rejected(client, admin):
    u = await make_user(client, admin, roles=["GL_ACCOUNTANT"])
    row = (await client.get(f"/admin/users/{u['id']}", headers=admin)).json()
    r = await client.patch(f"/admin/users/{u['id']}", headers=admin, json={"row_version": row["row_version"], "status": "DISABLED"})
    assert r.status_code == 200, r.text
    assert err(await login_raw(client, "DEMO", u["username"], u["password"])) == "INVALID_CREDENTIALS"
    assert (await client.get("/auth/me", headers=u["headers"])).status_code == 401


# ---------------------------------------------------------------- JWT
def _claims(user_id: str, tenant_id: str, **over) -> dict:
    now = datetime.now(timezone.utc)
    c = {"sub": user_id, "tid": tenant_id, "iat": now, "nbf": now, "exp": now + timedelta(minutes=5),
         "iss": "erp", "typ": "access", "jti": uniq()}
    c.update(over)
    return c


async def test_valid_forged_style_token_with_real_secret_is_accepted(client, seeded):
    """Sanity check for the negative JWT tests below (same claims, correct secret)."""
    t = jwt.encode(_claims(seeded["DEMO"]["users"]["admin"], seeded["DEMO"]["tenant_id"]), SECRET, algorithm="HS256")
    assert (await client.get("/auth/me", headers={"Authorization": f"Bearer {t}"})).status_code == 200


@pytest.mark.parametrize("variant", ["expired", "wrong_secret", "tampered_payload", "alg_none", "wrong_type",
                                     "wrong_issuer", "missing_tid", "garbage", "not_yet_valid"])
async def test_bad_jwts_rejected(client, seeded, admin, variant):
    uid, tid = seeded["DEMO"]["users"]["admin"], seeded["DEMO"]["tenant_id"]
    if variant == "expired":
        t = jwt.encode(_claims(uid, tid, exp=datetime.now(timezone.utc) - timedelta(seconds=5)), SECRET, algorithm="HS256")
    elif variant == "wrong_secret":
        t = jwt.encode(_claims(uid, tid), "another-secret-another-secret-another-secret", algorithm="HS256")
    elif variant == "tampered_payload":
        real = admin["Authorization"].split()[1]
        h, p, s = real.split(".")
        payload = json.loads(base64.urlsafe_b64decode(p + "=" * (-len(p) % 4)))
        payload["sub"] = seeded["ACME"]["users"]["admin"]
        p2 = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
        t = f"{h}.{p2}.{s}"
    elif variant == "alg_none":
        body = json.dumps(_claims(uid, tid), default=lambda d: int(d.timestamp())).encode()
        t = (base64.urlsafe_b64encode(b'{"alg":"none","typ":"JWT"}').decode().rstrip("=") + "."
             + base64.urlsafe_b64encode(body).decode().rstrip("=") + ".")
    elif variant == "wrong_type":
        t = jwt.encode(_claims(uid, tid, typ="refresh"), SECRET, algorithm="HS256")
    elif variant == "wrong_issuer":
        t = jwt.encode(_claims(uid, tid, iss="evil"), SECRET, algorithm="HS256")
    elif variant == "missing_tid":
        c = _claims(uid, tid)
        del c["tid"]
        t = jwt.encode(c, SECRET, algorithm="HS256")
    elif variant == "not_yet_valid":
        t = jwt.encode(_claims(uid, tid, nbf=datetime.now(timezone.utc) + timedelta(minutes=10)), SECRET, algorithm="HS256")
    else:
        t = "not.a.jwt"
    r = await client.get("/auth/me", headers={"Authorization": f"Bearer {t}"})
    assert r.status_code == 401, (variant, r.status_code, r.text)
    assert err(r) in ("INVALID_TOKEN", "UNAUTHORIZED")


async def test_jwt_with_cross_tenant_subject_is_rejected(client, seeded):
    """A validly signed token whose sub (DEMO user) does not belong to tid (ACME) must not authenticate."""
    t = jwt.encode(_claims(seeded["DEMO"]["users"]["admin"], seeded["ACME"]["tenant_id"]), SECRET, algorithm="HS256")
    r = await client.get("/auth/me", headers={"Authorization": f"Bearer {t}"})
    assert r.status_code == 401


async def test_no_auth_header(client):
    r = await client.get("/gl/journals")
    assert r.status_code == 401 and err(r) == "UNAUTHORIZED"
    r = await client.get("/gl/journals", headers={"Authorization": "Basic YWRtaW46YWRtaW4="})
    assert r.status_code == 401


async def test_login_and_failed_login_are_audited(client, admin, seeded):
    u = await make_user(client, admin)
    await login_raw(client, "DEMO", u["username"], "bad-password-xx")
    a = (await client.get("/admin/audit", headers=admin, params={"action": "LOGIN_FAILED", "entity_id": u["id"]})).json()
    assert a["total"] >= 1 and a["items"][0]["new_values"]["reason"] == "BAD_PASSWORD"
    assert "bad-password-xx" not in json.dumps(a)
    a = (await client.get("/admin/audit", headers=admin, params={"action": "LOGIN", "entity_id": u["id"]})).json()
    assert a["total"] >= 2   # initial login + login after forced password change
    async with app_sql(seeded["DEMO"]["tenant_id"]) as c:
        n = await c.fetchval("SELECT count(*) FROM fnd.audit_log WHERE action = 'LOGIN' AND user_id = $1::uuid", u["id"])
    assert n >= 2
