# Backend notes on the API contract (v1)

Everything in `docs/api-contract.md` is implemented at the stated paths. Deviations, clarifications and additions:

## Clarifications / behaviour the Frontend should know
- **Money** is returned as JSON numbers (e.g. `12500.0`); requests accept numbers or strings (`"12500.00"`). Max 2 decimals.
- **Login/refresh** response also contains `token_type: "bearer"`; `user` also has `email` and `locale`.
- **must_change_password**: while it is true, every endpoint outside `/auth/*` returns `403 PASSWORD_CHANGE_REQUIRED`.
  The UI should route the user to change-password. Admin-created users and reset passwords set this flag;
  the flag is also set at login when the password is older than `password_policy.max_age_days`.
- **Login errors**: `401 INVALID_CREDENTIALS` (unknown tenant/user/bad password, generic on purpose), `401 ACCOUNT_LOCKED`
  (after `lockout_threshold` failures for `lockout_minutes`, or locked by an admin).
- **Pagination**: `limit` 1..500 (default 50), else `422 VALIDATION_ERROR`.
- **Validation errors**: `422 VALIDATION_ERROR` with `details.fields = {"path.to.field": "message"}`.
  DFF: `422 DFF_INVALID` with `details.fields = {field_code: message}`. Journal lines: `422 INVALID_LINES` with
  `details.lines = {"<line_no>": {code, message, details}}` (codes `KFF_INVALID`, `KFF_CROSS_VALIDATION`, `DFF_INVALID`, `INVALID_LINE`).
- Other error codes: `UNAUTHORIZED`, `INVALID_TOKEN`, `FORBIDDEN` (details.required), `NOT_FOUND`, `STALE_ROW` (details.current_row_version),
  `DUPLICATE` (409), `JOURNAL_UNBALANCED`, `JOURNAL_INCOMPLETE`, `INVALID_STATUS`, `PERIOD_NOT_OPEN`, `LEDGER_ACCESS_DENIED`,
  `SELF_APPROVAL`, `NOT_ASSIGNEE`, `TASK_CLOSED`, `PASSWORD_POLICY`, `PASSWORD_REUSED`, `INVALID_CURRENT_PASSWORD`,
  `FILE_TOO_LARGE` (413), `IMPORT_BAD_FILE`, `UNSUPPORTED_FORMAT`, `INTERNAL_ERROR` (500, never with stack traces).
- Every response carries `X-Request-ID` (an incoming well-formed `X-Request-ID` is reused); it is also stored in `fnd.audit_log`.

## Deviations
- `GET /gl/trial-balance?format=pdf` → `400 UNSUPPORTED_FORMAT` (csv and xlsx work). JSON shape:
  `{ledger_id, ledger_code, period_id, period_name, currency_code, items:[{account, account_type, currency_code,
  begin_balance, period_dr, period_cr, end_balance}], total, totals:{begin_balance, period_dr, period_cr, end_balance}}`.
  Begin balance = activity of earlier periods in the same calendar (no year-end close / retained-earnings roll yet).
- `POST /gl/journals/{id}/reverse` creates the reversing journal (Dr/Cr swapped), approves and **posts it immediately** and
  marks the original `REVERSED`, all in one transaction. Requires `gl.journal.post` + `gl.journal.create`; the target
  period must be OPEN. Returns the new journal (201).
- Workflow assignee `{"field": "created_by.manager"}` is not supported yet (no manager hierarchy in the schema): submit fails
  with `422 WF_ASSIGNEE_NOT_FOUND`. `{"field": "<name>"}` resolves a user id from the document context.
  Only `APPROVAL` steps exist; steps run in order (`on_approve`/`on_reject` are accepted but fixed to next/end).
- KFF segment values and `POST .../combinations` require `gl.coa.manage` **or** `fnd.flex.manage`.
- `PATCH /gl/journals/{id}` only for `DRAFT`/`REJECTED`; editing a REJECTED journal puts it back to `DRAFT`. `lines`, when sent,
  replace all lines. `row_version` is required.
- `POST /gl/calendars/{id}/periods/generate {fiscal_year, start_month}`: 12 monthly periods starting at
  (fiscal_year, start_month); names like `JAN-27`. Existing names are skipped.
- `/gl/journals/{id}/submit` with total ≤ 10,000 (seed rule) goes straight to `APPROVED`.

## Additions (not in the contract)
- `GET /flex/kff/structures/{id}` (with segments), `GET/POST /flex/kff/structures/{id}/cross-validation-rules`
  (`include_filter`/`exclude_filter` like `{"COMPANY":["01"],"ACCOUNT":{"from":"4000","to":"4999"}}`; a combination is
  rejected if it does not match include, or matches a non-empty exclude).
- `GET /gl/ledgers/{id}`, `GET /gl/calendars/{id}/periods`, `GET /imports` (job list), `GET /notifications/inbox?unread_only=true`,
  `GET /gl/journals?q=` (journal_no / name search), `GET /admin/users?q=&status=`, `GET /admin/audit?action=`.
- `POST /admin/users`: `password` optional; if omitted a `temporary_password` is returned once. `role_ids` optional.
- `POST /admin/roles` / `PATCH`: `inherits_role_ids` (composite roles; cycles rejected). Role GET returns `privileges` + `inherits`.
- `POST /api-hub/clients/{id}/keys {scopes:[privilege codes], expires_at?}` → `{id, key_prefix, scopes, expires_at, key}`.
  Key format `erp_<8 chars>_<secret>`; effective privileges = run-as user's privileges ∩ scopes. `allowed_ips` is enforced.
- `POST /api-hub/webhooks {event_code, target_url (https only), client_id?}` → includes `secret` once. Deliveries are signed:
  `X-ERP-Timestamp: <unix>` and `X-ERP-Signature: sha256=<hex HMAC-SHA256(secret, "<timestamp>." + raw_body)>`.
- Import template XLSX: DFF columns are named `attr.<field_code>`; sheet `README` documents columns.
  `GL_ACCOUNT_VALUES` accepts an optional `structure_code` column when a tenant has more than one GL# structure.
  `GL_JOURNALS` groups rows by `journal_ref` (one journal per ref; rows of a failing journal are all ERROR).
  Upload returns the `imp.job` row (201); < 1,000 rows run synchronously, otherwise status `QUEUED` and the worker runs it.
- Event codes emitted: `gl.journal.posted`, `wf.task.assigned` (payload has `assignees`, `document`).

## QA review decisions (day 1) — frontend assumptions vs backend
Each mismatch from `frontend/README.md` "Contract assumptions" was checked against the code; the backend contract stays
as documented above (strict `extra=forbid` request models) and the **frontend was changed** unless noted.

| Topic | Backend (authoritative) | Fix |
|---|---|---|
| Inbox unread filter | `GET /notifications/inbox?unread_only=true` | frontend `ntfApi.inbox({unread})` now sends `unread_only` |
| Task document summary | `/wf/tasks/mine` items carry `document` (+ `entity_code`, `entity_id`, `assignee_role_code`) | InboxPage reads `document` (falls back to `summary`) |
| Line-level DFF errors | `422 INVALID_LINES`, `details.lines["<1-based line_no>"] = {code: "DFF_INVALID", message, details: {fields}}` | `dffErrorsFromError(err, 'lines[i]')` maps it |
| Journal update | `PATCH /gl/journals/{id}` has no `ledger_id` (a journal cannot change ledger) | `glApi.updateJournal` strips `ledger_id` |
| Webhook secret | server generates it; `POST /api-hub/webhooks` returns `secret` once; request has no `secret` | form field removed, secret shown once |
| DFF designer create | LOOKUP fields reference `lookup_type_code` (not id) | designer select uses the code |
| DFF designer edit | `PATCH /flex/fields/{id}` accepts only `label, is_required, max_length, min_value, max_value, regex, default_value, display_order, is_enabled` | `flexApi.updateField` sends only those keys |
| Org edit | `PATCH /orgs/{id}` accepts `row_version, parent_id, name, currency_code, country_code, tax_reg_no, is_active, attributes` | `orgApi.update` sends only those keys |
| User edit | `PATCH /admin/users/{id}` `status` is `ACTIVE`/`DISABLED` only; LOCKED via `/lock`, `/unlock` | UsersPage omits `status` for a LOCKED user |
| Workflow history | history rows now also carry `actor_name` (backend change) | — |
| Lists / `lookup_type_code` / refresh `user` / `roles`,`privileges` / `period_name`, `lines[].account` / periods `id` / KFF `segments` / delegate `comments` | already matched | — |

## Behaviour added by the QA review (day 1)
- `429 RATE_LIMITED` (+ `Retry-After`, `details.retry_after_seconds`): login per IP+tenant+username (30/min) and per IP
  for login/refresh (300/min); per user for Bearer requests (1200/min); per API client `rate_limit_per_min` for API keys.
  In-process token buckets (per replica) — use Redis when running more than one replica/worker. Env: `ERP_RATE_LIMIT_*`.
- `413 BODY_TOO_LARGE` for JSON bodies > `ERP_MAX_BODY_BYTES` (2 MB); `413 FILE_TOO_LARGE` for uploads > import limit + 1 MB.
- `POST /api-hub/clients/{id}/keys`: scopes the caller does not hold → `403 FORBIDDEN` (no privilege escalation via keys).
- `POST /api-hub/webhooks`: private/loopback/link-local/reserved targets (and names resolving to them) → `422 VALIDATION_ERROR`
  (`details.fields.target_url`); the worker re-resolves and pins the vetted IP on every delivery.
- DFF regex: patterns are evaluated with a 50 ms budget (`regex` module); a pattern that times out at definition time is rejected
  (`422 VALIDATION_ERROR`, `details.fields.regex`), at validation time the value fails with "misconfigured or too expensive".
- `GET /gl/ledgers/{id}`, `/gl/ledgers/{id}/periods`, period open/close: `403 LEDGER_ACCESS_DENIED` without data access.
- `POST /gl/ledgers`: `coa_structure_id` / `calendar_id` / `legal_entity_id` must exist in the tenant → `422 VALIDATION_ERROR`.
- Submit/post also require the journal to balance in **accounted** (ledger-currency) amounts → `422 JOURNAL_UNBALANCED`
  with `details.accounted_dr/accounted_cr` (per-line rounding of foreign-currency journals).
- `GET /wf/instances/{id}`: only workflow designers, the starter, assignees/actors, or users who can see the document → else `404`.
- `GET /imports`, `GET /imports/{id}`(+rows): own jobs only unless the caller holds `admin.audit.view`.
- Users of a non-ACTIVE tenant are rejected on every request and on refresh.
- CORS no longer sends `Access-Control-Allow-Credentials` (tokens are headers, not cookies); `*` is refused in `ERP_CORS_ORIGINS`.
