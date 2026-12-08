"""Helpers shared by the Tester suites (real database, no mocks)."""
from __future__ import annotations

import os
import uuid
from contextlib import asynccontextmanager

import asyncpg

STRONG = "Str0ng#Passw0rd-A"
STRONG2 = "Str0ng#Passw0rd-B"


def dsn() -> str:
    return os.environ["ERP_DATABASE_URL"].replace("postgresql+asyncpg://", "postgresql://")


def uniq(prefix: str = "t") -> str:
    return f"{prefix}{uuid.uuid4().hex[:8]}"


@asynccontextmanager
async def app_sql(tenant_id: str | None = None, user_id: str | None = None, all_ledgers: bool = True):
    """A raw connection as erp_app_login (the API's DB role) inside one transaction that is rolled back."""
    conn = await asyncpg.connect(dsn())
    tx = conn.transaction()
    await tx.start()
    try:
        await conn.execute("SELECT set_config('app.tenant_id', $1, true), set_config('app.user_id', $2, true), "
                           "set_config('app.all_ledgers', $3, true)",
                           tenant_id or "", user_id or "", "on" if all_ledgers else "off")
        yield conn
    finally:
        await tx.rollback()
        await conn.close()


async def role_map(client, admin) -> dict[str, str]:
    r = await client.get("/admin/roles", headers=admin, params={"limit": 500})
    assert r.status_code == 200, r.text
    return {x["code"]: x["id"] for x in r.json()["items"]}


async def make_user(client, admin, roles=(), tenant: str = "DEMO", password: str = STRONG,
                    activate: bool = True) -> dict:
    """Create a user through the admin API; optionally do the forced first password change.
    Returns {id, username, password, headers, login_body}."""
    rm = await role_map(client, admin)
    username = uniq("u.")
    r = await client.post("/admin/users", headers=admin, json={
        "username": username, "email": f"{username}@test.example", "display_name": username,
        "password": password, "role_ids": [rm[c] for c in roles]})
    assert r.status_code == 201, r.text
    u = r.json()
    out = {"id": u["id"], "username": username, "password": password, "tenant": tenant, "row": u}
    if activate:
        tok = await login_raw(client, tenant, username, password)
        assert tok.status_code == 200, tok.text
        h = {"Authorization": f"Bearer {tok.json()['access_token']}"}
        c = await client.post("/auth/change-password", headers=h,
                              json={"current_password": password, "new_password": STRONG2})
        assert c.status_code == 204, c.text
        out["password"] = STRONG2
        tok = await login_raw(client, tenant, username, STRONG2)
        assert tok.status_code == 200, tok.text
        out["tokens"] = tok.json()
        out["headers"] = {"Authorization": f"Bearer {tok.json()['access_token']}"}
    return out


async def login_raw(client, tenant, username, password):
    return await client.post("/auth/login", json={"tenant_code": tenant, "username": username, "password": password})


def err(r) -> str:
    try:
        return r.json()["error"]["code"]
    except Exception:  # noqa: BLE001
        return f"<no envelope: {r.status_code}>"


def find_period(periods: list[dict], name: str) -> dict:
    return next(p for p in periods if p["name"] == name)
