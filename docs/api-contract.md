# Day-1 API contract (v1)  — agreed by Lead, Backend, Frontend

Base path: `/api/v1`. JSON only. Errors: `{"error": {"code": "STRING", "message": "...", "details": {...}}}` with proper HTTP status.
Auth: `Authorization: Bearer <access JWT>` (15 min) or `X-API-Key: <key>` for integrations.
Every list endpoint supports `?limit=50&offset=0` and returns `{"items": [...], "total": n}`.
Optimistic locking: updates send `row_version`; mismatch -> 409 `STALE_ROW`.

## Auth
- POST /auth/login            {tenant_code, username, password} -> {access_token, refresh_token, expires_in, user:{id, username, display_name, must_change_password, privileges:[...]}}
- POST /auth/refresh          {refresh_token} -> same as login (rotates refresh token; reuse of an old token revokes the family)
- POST /auth/logout           {refresh_token} -> 204
- POST /auth/change-password  {current_password, new_password} -> 204
- GET  /auth/me               -> user object above

## Admin (privileges admin.user.manage / admin.role.manage / admin.audit.view)
- GET/POST /admin/users, GET/PATCH /admin/users/{id}, POST /admin/users/{id}/lock, POST /admin/users/{id}/unlock, POST /admin/users/{id}/reset-password -> {temporary_password}
- PUT  /admin/users/{id}/roles   {role_ids:[...]}
- GET/POST /admin/roles, GET/PATCH /admin/roles/{id}, PUT /admin/roles/{id}/privileges {privilege_codes:[...]}
- GET  /admin/privileges
- GET  /admin/audit?entity_code=&entity_id=&user_id=&from=&to=

## Flexfields (fnd.flex.manage to change; any authenticated user can read definitions)
- GET  /flex/entities
- GET  /flex/fields?entity_code=gl.journal_header&context_code=   -> field definitions (GLOBAL + context)
- POST /flex/fields, PATCH /flex/fields/{id}, DELETE /flex/fields/{id} (disable only if values exist)
- KFF: GET/POST /flex/kff/structures, POST /flex/kff/structures/{id}/segments, GET/POST /flex/kff/segments/{id}/values
- POST /flex/kff/structures/{id}/combinations {segments:[...]} -> validates values + cross-validation rules, returns/creates combination
- Any entity with `attributes`: client sends `attributes: {field_code: value}`; server validates against definitions (type, required, lookup, regex, min/max) -> 422 `DFF_INVALID` with per-field details.

## Workflow (wf.definition.manage, wf.task.act)
- GET/POST /wf/definitions, POST /wf/definitions/{id}/versions {condition, graph}, POST /wf/versions/{id}/activate
- GET  /wf/tasks/mine?status=OPEN
- POST /wf/tasks/{id}/approve {comments}, POST /wf/tasks/{id}/reject {comments}, POST /wf/tasks/{id}/delegate {user_id}
- GET  /wf/instances/{id} (with tasks + history)
Graph format: {"steps":[{"code":"MGR","type":"APPROVAL","assignee":{"role":"GL_MANAGER"}|{"user_id":"..."}|{"field":"created_by.manager"},"due_hours":24}, ...],"on_approve":"next","on_reject":"end"} — steps run in order; a step can carry "condition" to be skipped.

## Notifications (ntf.manage)
- GET /notifications/inbox (current user's IN_APP), POST /notifications/{id}/read
- GET/POST /ntf/templates, GET/POST /ntf/rules, GET/POST /ntf/channels

## API hub (api.client.manage)
- GET/POST /api-hub/clients, POST /api-hub/clients/{id}/keys -> {key} (shown once), DELETE /api-hub/keys/{id}
- GET/POST /api-hub/webhooks
- OpenAPI at /api/v1/openapi.json, docs UI at /api/docs (disabled in production by config)

## Import (imp.run + template's privilege)
- GET  /imports/templates, GET /imports/templates/{code}/file -> XLSX with headers incl. DFF columns
- POST /imports (multipart: template_code, mode=VALIDATE|LOAD, file) -> job
- GET  /imports/{id}, GET /imports/{id}/rows?status=ERROR

## Organizations / lookups
- GET/POST /orgs, GET/PATCH /orgs/{id}; GET/POST /lookups, GET/POST /lookups/{code}/values

## GL
- GET/POST /gl/ledgers, GET/POST /gl/calendars, POST /gl/calendars/{id}/periods/generate {fiscal_year, start_month}
- GET /gl/ledgers/{id}/periods, POST /gl/ledgers/{id}/periods/{period_id}/open|close
- GET /gl/journals?ledger_id=&period_id=&status=, POST /gl/journals, GET/PATCH /gl/journals/{id}
  body: {ledger_id, name, description, category_code, accounting_date, currency_code, exchange_rate, attributes, lines:[{account:"01-1000-4100" | ccid, entered_dr, entered_cr, description, attributes}]}
- POST /gl/journals/{id}/submit  -> balanced check, starts workflow if a definition matches else -> APPROVED
- POST /gl/journals/{id}/post    -> period must be OPEN; updates gl.balance; emits event gl.journal.posted
- POST /gl/journals/{id}/reverse {accounting_date} -> new journal
- GET /gl/journals/{id}/qr -> PNG QR code (encodes signed document URL)
- GET /gl/trial-balance?ledger_id=&period_id=  (JSON, ?format=xlsx|csv|pdf)
