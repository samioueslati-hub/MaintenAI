# MaintenAI frontend

React 19 + TypeScript + Vite, TanStack Query, React Router, Tailwind CSS 4, Recharts,
i18next (French interface, translation-ready).

Current scope:

* **Phase 3.1**: sign-in, registration, session restore, company picker and creation, app
  shell with permission-filtered navigation, and the KPI dashboard (period picker, KPI
  tiles, charts with table views, CSV exports).
* **Phase 3.2, equipment** (`/c/:companyId/equipment`): fleet list (search, status,
  criticality, department and category filters in the URL, pagination), create and edit
  forms, detail page (overview, documents, QR code, work-order history), department and
  category management, and a QR scanner (camera via BarcodeDetector or jsQR, or manual
  entry).
* **Phase 3.3, inventory** (`/c/:companyId/inventory`): spare parts list (search, low-stock
  and archived filters, low-stock alert), create and edit, part detail with the stock ledger,
  receipts / returns (optionally from a work order) / adjustments (reason and explicit
  confirmation) / opening balance, archive and restore, and stock valuation.
* **Phase 3.4, maintenance** (`/c/:companyId/requests`, `/work-orders`, `/plans`):
  * maintenance requests: list with filters, create (also from an equipment page through
    "Signaler une panne"), edit, review / approve / reject with a reason, photo and document
    attachments, and conversion into a work order;
  * work orders: list (status, priority, type, "assigned to me", overdue), create (from an
    equipment or an approved request), edit, start / hold / resume / complete (summary
    required) / cancel (reason required), assignees, checklist, comments, interventions
    (time, labour and other costs) and spare parts used (stock consumption);
  * preventive plans: list (active, due within 7 days), create, edit, checklist,
    activate / deactivate, delete (only before any work order exists), generate the next
    occurrence or every due occurrence.

* **Phase 3.5D, settings and account**:
  * company settings (`/c/:companyId/settings`, `company.manage`): name, country (ISO code
    with its name), default language and time zone; slug, status and creation date are
    read-only. Only changed fields are sent (`PATCH /companies/{id}`); a time-zone change is
    confirmed first (due dates, preventive "today", dashboard periods). After a save the
    company context and the company list are refreshed, so the new name and time zone apply
    without a reload. Departments and categories stay under equipment (linked from here);
  * my account (`/account`, every signed-in user, linked from the sidebar and the company
    picker): password change (`POST /me/password`; other sessions are revoked by the API)
    and "sign out everywhere" (`POST /auth/logout-all`, confirmed).

The team module still shows a "Bientôt disponible" page; its API already exists. The
interface is French only: the company's default language is stored but does not switch it.

## Run

```bash
# API (from backend/): uv run uvicorn app.main:app --port 8001
cd frontend
npm install
npm run dev          # http://localhost:5173
```

Vite proxies `/api` to `http://127.0.0.1:8001` (override with `MAINTENAI_API_URL`).
The browser therefore only talks to one origin: no CORS setting is needed in
`backend/.env`, and the API's Origin check accepts the requests.

```bash
npm test             # Vitest + Testing Library
npm run typecheck
npm run build        # dist/
```

## Security model (matches docs/api-security.md)

* **Access token in memory only** (never localStorage/sessionStorage). A reload restores
  the session through the HttpOnly refresh cookie (`Path=/api/v1/auth`), which JavaScript
  cannot read.
* `/auth/refresh` and `/auth/logout` send `X-CSRF-Token`, taken from the last token
  response or, after a reload, from the readable CSRF cookie.
* Refresh is single-flight: concurrent 401s share one rotation. A `409 refresh_conflict`
  (another tab rotated first) is retried once with the cookie the other tab received. If
  the session cannot be renewed the user is signed out and the query cache is cleared.
* Permissions only hide navigation and buttons; the API enforces every check. The company
  id in the URL is verified with `GET /companies/{id}/context` before anything renders.
* Only the last company **id** is kept in localStorage, to reopen it.
* Equipment documents are uploaded as multipart and downloaded with the bearer token; the
  storage key is never requested or shown. The browser checks extension, emptiness and
  the 25 MiB size before uploading. The API keeps the real limit (`MAINTENAI_DOCUMENT_MAX_BYTES`)
  and enforces it either way.
* QR images are fetched with the bearer token and shown as `<img>` object URLs, so the SVG
  cannot run scripts. The token itself is not displayed.
* Stock is never edited from a form: every change is a `POST .../transactions` movement, and
  the page shows the balance the API returns. Overdraws are refused before sending when the
  part forbids negative stock, and the API's `409 insufficient_stock` is shown on the
  quantity either way. Negative stock can only be switched on by `company.manage`
  holders (the checkbox is disabled otherwise and the API enforces it). Archived parts
  offer no movement. Ledger rows keep the unit cost recorded at the time.
* CSV exports are fetched with the bearer token and saved as a blob (a plain link cannot
  carry the token).
* Maintenance actions are offered from `src/maintenance/rules.ts`, which mirrors the API's
  rules (who reviews, which transitions an executor may make, only on work orders assigned
  to them, only managers cancel...). These are display hints: the API and the database
  policies decide. Due dates and intervention times are typed in the **company's** time
  zone and sent as UTC instants (`src/maintenance/time.ts`).
* Passwords typed on the account page live only in that form's state (no query/mutation
  cache, no storage, never logged) and are cleared after a successful change. "Sign out
  everywhere" clears the session, the query cache and the remembered company only once the
  API confirms; if the call fails the current session is kept.

In production, serve `dist/` and the API under the same origin behind the reverse proxy
(the refresh cookie is `SameSite=Strict` and scoped to `/api/v1/auth`).

## QR labels and deep links

The API encodes `<MAINTENAI_FRONTEND_URL>/scan/<company_id>/<qr_token>` in each label when
`MAINTENAI_FRONTEND_URL` is set in `backend/.env`, otherwise `MAINTENAI:EQ:<company_id>:<token>`.
The `/scan/:companyId/:token` route resolves either form after sign-in, and only for
members with `equipment.view` in that company. A code from another company opens that
company's link instead of searching the current one.

## Layout

```
src/api/          fetch client (tokens, refresh, errors), response types
src/auth/         AuthProvider (restore, login, logout, logout everywhere)
src/company/      company context and permission checks
src/layout/       app shell, navigation, permission guard
src/pages/        sign-in, registration, company picker
src/dashboard/    dashboard page, charts, period maths
src/equipment/    equipment list, form, detail, documents, QR, groups, scanner
src/inventory/    spare parts list, form, detail and ledger, movements, valuation
src/maintenance/  requests, work orders (interventions, parts used), preventive plans
src/settings/     company settings, time-zone list
src/account/      my account: password change, sign out everywhere
src/components/   shared UI (buttons, fields, dialogs, toasts, pagination, section tabs)
src/test/         test harness (scripted fetch, whole-app render)
src/i18n/         i18next setup, fr.ts messages, number/date formatting
```

## Charts

Single-series bars in categorical slot 1, thin marks with rounded ends, recessive grid,
value labels at bar ends, a hover tooltip per bar and a table view for each chart.
Critical figures (overdue work) use an icon and a label, never colour alone. Light and
dark themes are separate token sets in `src/index.css`.

## Adding a language

Copy `src/i18n/fr.ts` to e.g. `en.ts` with the same keys and register it in
`src/i18n/index.ts`.
