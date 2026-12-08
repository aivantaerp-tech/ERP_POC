"""Shared fixtures.

* Builds `erp_test` from db/migrations via scripts/setup_db.sh --reset (set ERP_TEST_SKIP_DB_SETUP=1 to reuse it;
  PSQL_SUPER can point at a non-sudo superuser connection, e.g. in CI).
* Seeds tenants DEMO and ACME through scripts/seed_demo.py (same code path as dev).
* `client` is an httpx.AsyncClient bound to the ASGI app; `login(tenant, user)` returns auth headers;
  `admin`, `accountant`, `manager`, `acme_admin` are ready-made header dicts.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("ERP_ENV", "test")
os.environ.setdefault("ERP_DATABASE_URL", "postgresql+asyncpg://erp_app_login:erp_app_dev_password@127.0.0.1:5432/erp_test")
os.environ.setdefault("ERP_JWT_SECRET", "test-secret-test-secret-test-secret-0123456789")
os.environ["ERP_DB_NULLPOOL"] = "1"
os.environ.setdefault("ERP_STORAGE_DIR", str(ROOT / "var" / "test-storage"))

PASSWORDS = {"DEMO": {"admin": "Admin#Test-Passw0rd", "gl.accountant": "Demo#Test-Passw0rd", "gl.manager": "Demo#Test-Passw0rd"},
             "ACME": {"admin": "Acme#Test-Passw0rd", "gl.accountant": "Acme#Test-Passw0rd", "gl.manager": "Acme#Test-Passw0rd"}}


@pytest.fixture(scope="session")
def _database():
    if os.environ.get("ERP_TEST_SKIP_DB_SETUP") != "1":
        env = {**os.environ, "ERP_DB_NAMES": "erp_test"}
        subprocess.run([str(ROOT / "scripts" / "setup_db.sh"), "--reset"], check=True, env=env,
                       stdout=subprocess.DEVNULL)
    return True


@pytest.fixture(scope="session")
async def seeded(_database):
    from scripts.seed_demo import seed_tenant
    out = {}
    for code in ("DEMO", "ACME"):
        out[code] = await seed_tenant(code, f"{code} test", admin_password=PASSWORDS[code]["admin"],
                                      demo_password=PASSWORDS[code]["gl.accountant"], quiet=True)
    return out


@pytest.fixture(scope="session")
async def client(seeded):
    import httpx
    from app.main import app
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test/api/v1") as c:
        yield c


@pytest.fixture(scope="session")
def login(client):
    async def _login(tenant: str = "DEMO", username: str = "admin", password: str | None = None) -> dict:
        pw = password or PASSWORDS[tenant][username]
        r = await client.post("/auth/login", json={"tenant_code": tenant, "username": username, "password": pw})
        assert r.status_code == 200, r.text
        return {"Authorization": f"Bearer {r.json()['access_token']}"}
    return _login


@pytest.fixture(scope="session")
async def admin(login):
    return await login("DEMO", "admin")


@pytest.fixture(scope="session")
async def accountant(login):
    return await login("DEMO", "gl.accountant")


@pytest.fixture(scope="session")
async def manager(login):
    return await login("DEMO", "gl.manager")


@pytest.fixture(scope="session")
async def acme_admin(login):
    return await login("ACME", "admin")


@pytest.fixture(scope="session")
async def ledger(client, accountant):
    led = (await client.get("/gl/ledgers", headers=accountant)).json()["items"][0]
    periods = (await client.get(f"/gl/ledgers/{led['id']}/periods", headers=accountant)).json()["items"]
    led["open_period"] = next(p for p in periods if p["status"] == "OPEN")
    return led


def journal_body(ledger: dict, amount, **kw) -> dict:
    return {"ledger_id": ledger["id"], "name": kw.pop("name", "Test journal"),
            "accounting_date": ledger["open_period"]["start_date"],
            "lines": [{"account": kw.pop("dr_account", "01-1000-6100"), "entered_dr": str(amount)},
                      {"account": kw.pop("cr_account", "01-0000-2000"), "entered_cr": str(amount)}], **kw}


# ---------------------------------------------------------------- Tester additions
PASSWORDS["FLX"] = {"admin": "Flx#Test-Passw0rd1", "gl.accountant": "Flx#Test-Passw0rd2", "gl.manager": "Flx#Test-Passw0rd2"}


@pytest.fixture(scope="session")
async def flx(seeded, login):
    """A third, throw-away tenant for tests that change tenant-wide configuration (DFF/KFF definitions)."""
    from scripts.seed_demo import seed_tenant
    out = await seed_tenant("FLX", "Flex test", admin_password=PASSWORDS["FLX"]["admin"],
                            demo_password=PASSWORDS["FLX"]["gl.accountant"], quiet=True)
    out["admin"] = await login("FLX", "admin")
    out["manager"] = await login("FLX", "gl.manager")
    out["accountant"] = await login("FLX", "gl.accountant")
    return out
