# ERP frontend

React 18 + TypeScript (strict) + Vite + Ant Design 5 + React Router 6 + TanStack Query 5.
Built against `../docs/api-contract.md` (REST, base `/api/v1`).

## Run

```bash
npm install
npm run dev          # http://localhost:5173, proxies /api -> http://localhost:8000
```

## Scripts

| Command | What it does |
|---|---|
| `npm run dev` | Vite dev server with `/api` proxy to `http://localhost:8000` |
| `npm run build` | `tsc --noEmit` then production build to `dist/` |
| `npm run preview` | Serve the built `dist/` locally |
| `npm run typecheck` / `npx tsc --noEmit` | Type check only |
| `npm run lint` | ESLint (typescript-eslint, react-hooks), zero warnings allowed |
| `npm test -- --run` | Vitest + Testing Library, single run |

## Environment variables

| Variable | Default | Notes |
|---|---|---|
| `VITE_API_BASE` | `/api/v1` | Base URL of the API. Build-time (Vite inlines it). Keep it relative so the same image works behind the nginx proxy. |

Copy `.env.example` to `.env.local` to override in development.

## Docker

```bash
docker build -t erp-frontend .            # optional: --build-arg VITE_API_BASE=/api/v1
docker run -p 8080:8080 erp-frontend       # expects the API container reachable as api:8000
```

Multi-stage: `node:22-alpine` builds, `nginx:alpine` serves `dist/` on port 8080 with SPA fallback,
proxies `/api/` to `http://api:8000`, sets security headers (CSP, HSTS, X-Frame-Options DENY,
nosniff, Referrer-Policy, Permissions-Policy, COOP), long-caches hashed assets and never caches
`index.html`. Health check: `GET /healthz`.

## Token storage (trade-off)

* **Access token: memory only** (a module variable in `src/api/client.ts`). It is never written to
  `localStorage`/`sessionStorage`, so it is not left on disk or readable from storage by other
  scripts/extensions later, and it disappears on reload or tab close. Lifetime is 15 min.
* **Refresh token: `sessionStorage`.** This lets a reload in the same tab resume the session (the app
  calls `/auth/refresh` at start-up). It is per-tab and cleared when the tab closes, unlike
  `localStorage`. The trade-off: script running in the page (XSS) *can* read it. Mitigations: strict CSP
  in nginx (`script-src 'self'`), refresh rotation with reuse detection on the server (reuse revokes
  the whole family), logout revokes server-side.
* The stronger option is an `HttpOnly; Secure; SameSite=Strict` refresh cookie set by the API; that
  needs a contract change (cookie on `/auth/login` and `/auth/refresh`, CSRF consideration). The client
  is isolated in `tokenStore` so switching is a small change.
* On a `401` the client performs **one** refresh (shared by concurrent requests) and retries; if the
  refresh fails the session is cleared and the user is sent to the login page.

## Structure

```
src/api/            typed client (client.ts) + one module per area (auth, admin, flex, gl, workflow, imports, notifications, apihub, orgs)
src/auth/           AuthProvider, useAuth, RequireAuth, <RequirePrivilege code="..."> guard, privilege codes
src/components/     DynamicFlexFields (+ validation), AccountInput (KFF segment helper), QueryState, PageHeader, StatusTag
src/layout/         App shell: privilege-filtered side menu, notification bell, user menu, LTR/RTL switch
src/pages/admin     Users, Roles (privilege checklist by module), Audit log, Organizations (with DFF)
src/pages/flex      DFF field designer with live preview, KFF structures / segments / values / combination check
src/pages/gl        Journals list, journal entry (header + lines + DFF + balance), trial balance + exports, periods
src/pages/workflow  Approval inbox (approve / reject / delegate), instance history timeline
src/pages/imports   Template download, validate upload, row errors, load
src/pages/notifications, src/pages/apihub
```

## Descriptive flexfields

`<DynamicFlexFields entityCode contextCode value onChange />` reads `/flex/fields` and renders one
control per enabled field (TEXT→Input, NUMBER→InputNumber, DATE→DatePicker (ISO `YYYY-MM-DD`),
BOOLEAN→Checkbox/Switch, LOOKUP→Select, REFERENCE→Input). It applies required / regex / max_length /
min / max / lookup checks client-side and shows `422 DFF_INVALID` details on the matching field
(`dffErrorsFromError(err, 'lines[0]')` for line-level errors). It is used on the journal header
(context = `category_code`), journal lines, and organizations (context = `org_type`). A field added in the
DFF designer appears on those forms with no code change.

## RTL / Arabic

`ConfigProvider direction` is driven by `DirectionProvider` (user menu → "Right-to-left layout"). Adding
Arabic means passing `antd/locale/ar_EG` to `ConfigProvider` and translating strings.

## Contract (verified against the backend by QA, day 1)

See `backend/CONTRACT_NOTES.md` "QA review decisions" for the full table. In short:

* List endpoints return `{items,total}` (the client still tolerates a bare array for `/flex/fields`, periods, trial balance, lookup values).
* `/flex/fields` returns `lookup_type_code` (no embedded values) → `/lookups/{code}/values` is called. The designer creates LOOKUP
  fields with `lookup_type_code` and PATCHes only the mutable keys (`label, is_required, max_length, min_value, max_value, regex,
  default_value, display_order, is_enabled`).
* Header DFF errors: `422 DFF_INVALID` with `details.fields = {code: msg}`. Line DFF errors: `422 INVALID_LINES` with
  `details.lines["<1-based line_no>"].details.fields`; `dffErrorsFromError(err, 'lines[0]')` handles both.
* `POST /auth/refresh` returns `user` like login; start-up also calls `/auth/me`.
* `PATCH /gl/journals/{id}` is sent without `ledger_id`; `PATCH /orgs/{id}` without `code`/`org_type`; user PATCH never sends `LOCKED`.
* `/wf/tasks/mine` items carry `entity_code`, `entity_id` and `document` (shown in the inbox); history rows carry `actor_name`.
* `/notifications/inbox?unread_only=true`; `/wf/tasks/{id}/delegate` accepts optional `comments`.
* Webhook signing secrets are generated by the server and shown once after creation.
* `429 RATE_LIMITED` and `413 BODY_TOO_LARGE`/`FILE_TOO_LARGE` are shown with the server message.
