# ERP backend (FastAPI modular monolith)

```
app/core/          config (env), db, request context + RLS, security, errors, middleware, audit
app/platform/      auth, admin, flex (DFF/KFF), workflow (engine.py), notifications, apihub, imports, orgs (+lookups)
app/modules/gl/    ledgers, calendars, periods, journals, trial balance, workflow callback
app/worker.py      outbox -> notifications/webhooks, message delivery, job queue (FOR UPDATE SKIP LOCKED)
scripts/           setup_db.sh, seed_demo.py, smoke_test.py
```

## Security model in one paragraph
The API connects only as `erp_app_login` (LOGIN, member of `erp_app`, **not** superuser, **no** BYPASSRLS). Each request
runs in one transaction that starts with `set_config('app.tenant_id'|'app.user_id'|'app.all_ledgers', $1, true)`
(bound parameters), so PostgreSQL RLS isolates tenants and ledgers. Three pre-tenant lookups (API key, refresh token,
audit of unknown-tenant login) go through narrow `SECURITY DEFINER` functions owned by the NOLOGIN role `erp_resolver`
(migration `005_backend_support.sql`).

## Run locally
```bash
cd backend
python3 -m venv .venv && . .venv/bin/activate && pip install -r requirements-dev.txt
cp .env.example .env            # set ERP_JWT_SECRET (>= 32 chars) and ERP_DB_APP_PASSWORD; ERP_DATABASE_URL must use the same password
set -a && . ./.env && set +a
./scripts/setup_db.sh           # creates erp_dev + erp_test, roles, applies db/migrations/*.sql as erp_owner (--reset to recreate)
python scripts/seed_demo.py     # tenant DEMO: admin, gl.accountant, gl.manager (passwords printed once unless set in env)
python scripts/seed_demo.py --tenant ACME    # optional second tenant (isolation testing)
uvicorn app.main:app --reload --port 8000    # docs: http://localhost:8000/api/docs, spec: /api/v1/openapi.json
python -m app.worker            # second terminal
```
`setup_db.sh` uses `sudo -u postgres psql` by default; set `PSQL_SUPER="psql -h host -U postgres"` otherwise.

Smoke test against the running API: `ERP_ADMIN_PASSWORD=.. ERP_DEMO_PASSWORD=.. ERP_ACME_PASSWORD=.. python scripts/smoke_test.py`

## Rate limiting / proxies
In-process token buckets (`app/core/ratelimit.py`, env `ERP_RATE_LIMIT_*`, API clients use `rate_limit_per_min`). They are per
process: with several replicas or uvicorn workers move them to Redis. Behind a reverse proxy set `FORWARDED_ALLOW_IPS` to the
proxy address (the image defaults to `127.0.0.1`); never `*` while the API port is reachable directly.

## Tests
`python -m pytest -q` — `tests/conftest.py` rebuilds `erp_test` from the migrations (`ERP_TEST_SKIP_DB_SETUP=1` to reuse),
seeds DEMO + ACME and exposes `client`, `login()`, `admin`, `accountant`, `manager`, `acme_admin`, `ledger`, `journal_body()`.

Running the suite while someone else runs it on the same server: the fixture always rebuilds `erp_test`, so use a private
DB, e.g. `ERP_DB_NAMES=erp_qa scripts/setup_db.sh --reset && ERP_TEST_SKIP_DB_SETUP=1
ERP_DATABASE_URL=postgresql+asyncpg://erp_app_login:erp_app_dev_password@127.0.0.1:5432/erp_qa python -m pytest -q`.

## Docker
From the repo root: `cp backend/.env.example .env` (fill in secrets, keep `ERP_DATABASE_URL` as is — compose overrides it),
`docker compose up -d --build`, then `docker compose run --rm api python scripts/seed_demo.py`.
Image: python:3.13-slim, non-root uid 10001, read-only root FS in compose. `ERP_ENV=production` disables `/api/docs`.

## Demo data (seed)
CORP_COA (`COMPANY(2)-COST_CENTER(4)-ACCOUNT(4)`, e.g. `01-1000-6100`), calendar MONTHLY with 2027 periods, ledger
`US_PRIMARY` (USD) with the period containing today open (JAN-27 if today is outside 2027), workflow
`GL_JOURNAL_APPROVAL` (total_dr > 10,000 → role GL_MANAGER), notification rules for `wf.task.assigned` and `gl.journal.posted`,
DFF `reference_no` on journal headers, cross-validation rule "company 02 cannot use cost center 2000".
`gl.accountant` sees the ledger through `sec.data_access`; `admin`/`gl.manager` hold `gl.all_ledgers`.
