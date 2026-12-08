# Test report: Tester, 2026-12-07

## How to run
```bash
cd backend && . .venv/bin/activate
python -m pytest -q --cov=app --cov-config=tests/.coveragerc     # rebuilds erp_test from db/migrations, seeds DEMO/ACME (+FLX)
cd ../frontend && npm test -- --run
```
The tests run against the real PostgreSQL 16 database: the API goes through `httpx.ASGITransport`, and the SQL-level tests connect as
`erp_app_login`. Nothing is mocked. `tests/.coveragerc` sets `concurrency = greenlet,thread`. Without it, coverage loses
lines after SQLAlchemy greenlet switches and reports about 62%.
The `flx` fixture (in conftest) seeds a third tenant, FLX, for tests that change tenant-wide DFF and KFF definitions.

## Results (final run)
| Suite | Tests | Result |
|---|---|---|
| test_auth.py | 29 | pass |
| test_rbac.py | 70 | pass |
| test_tenant_isolation.py | 89 | pass |
| test_flex.py | 41 | pass |
| test_gl.py | 33 | pass |
| test_workflow.py | 13 | pass |
| test_imports.py | 18 | pass |
| test_security.py | 41 | pass |
| test_contract.py | 32 | 24 pass, **8 xfail (open BUGs)** |
| test_smoke.py (Backend's) | 9 | pass |
| **Backend total** | **375** | **367 passed, 0 failed, 8 xfailed** |
| Frontend (vitest, 6 files) | 23 | 23 passed (includes new `components/flex/backendContract.test.tsx`) |

**Coverage (`pytest --cov=app`): 87%** (2912 statements, 370 missed). Lowest: `app/worker.py` 30% (only `process_outbox` is
exercised; SMTP and webhook delivery are not), `core/netguard.py` 50%, `notifications/service.py` 67%.

## Open bugs (xfail strict), ranked by severity
All of them are mismatches between the frontend and the backend contract. Each one breaks a UI flow.
1. **High: journal edit is broken.** `PATCH /gl/journals/{id}`: JournalEditPage sends the full `JournalInput` including `ledger_id`, but
   `JournalPatch` uses extra=forbid, so the request gets 422 `ledger_id: Extra inputs are not permitted`. Saving an existing or rejected journal from the UI fails.
2. **High: DFF designer edit is broken.** `PATCH /flex/fields/{id}` receives `entity_code, field_code, data_type, context_code, is_searchable`, which gives 422.
3. **High: DFF designer cannot create LOOKUP fields.** `POST /flex/fields` receives `lookup_type_id`, but the backend accepts only `lookup_type_code`, so the request gets 422.
4. **High: organization edit is broken.** `PATCH /orgs/{id}` receives `code` and `org_type`, which `OrgPatch` forbids, so the request gets 422.
5. **Medium: webhook create is broken.** `POST /api-hub/webhooks` receives a user-chosen `secret`, which `WebhookIn` forbids, so the request gets 422. Note that the server generates the secret itself.
6. **Low: the inbox does not show the document.** `GET /wf/tasks/mine` items have `document`, but InboxPage reads `summary`, so the journal number and amount are not shown.
7. **Low: the unread filter is ignored.** `GET /notifications/inbox?unread=true` ignores the parameter, because the backend uses `unread_only`. The bell compensates by counting on the client side, but `total` is wrong.
8. **Low: a locked user cannot be saved.** UsersPage puts a LOCKED user's `status: "LOCKED"` into the form and PATCHes it, but `UserPatch` accepts only ACTIVE or DISABLED, so the request gets 422.

## Bugs found and fixed while the suite was being written
These were fixed by the parallel QA work. They are now ordinary regression tests.
- Tenant child tables that have no `tenant_id` had no RLS. These are `sec.password_history`, `sec.refresh_token`, `api.key`, `sec.user_role`, `imp.job_row` and others. With no tenant context set,
  `erp_app` could read the password, refresh-token and API-key hashes of every tenant. Migration 006 fixed this, and `test_sql_tenant_child_tables_without_tenant_context_are_empty` covers it.
- `gl.journal_line` had no ledger-access policy, so the lines of ungranted ledgers were readable. Separately, the posted-line trigger read the header under RLS: when the header was hidden, the guard did nothing. Migration 007 fixed both.
- The header of a POSTED journal was mutable in SQL (`total_dr` and other fields). Migration 007 fixed this with `trg_gl_posted_header`.
- `GET /gl/ledgers/{id}` returned an ungranted ledger to a user without access. It now returns 403.
- `POST /gl/ledgers` accepted another tenant's `coa_structure_id` and `calendar_id` (FK checks bypass RLS). It now returns 422.
- A non-UTF-8 CSV upload caused a 500. It now returns 422 `IMPORT_BAD_FILE`.
- On the frontend, `dffErrorsFromError` ignored `INVALID_LINES`, so line DFF errors were never shown. This was fixed in `flexValidation.ts`.

## Notes
- The shapes in the README's frontend contract assumptions match the backend: `/flex/fields` shape, `DFF_INVALID.details.fields`, refresh includes `user`,
  user and role detail include roles and privileges, journal `lines[].account` and `period_name`, period `id` and `status`, KFF structures include `segments`,
  tasks include `entity_code` and `entity_id`, delegate accepts `comments`. The exceptions are the `summary` and `unread` items above.
- Twice during the session, `setup_db.sh --reset` failed with psql exit 3 while QA was editing migrations. A rerun succeeded both times. If the
  two people keep sharing `erp_test`, CI should use its own database.
