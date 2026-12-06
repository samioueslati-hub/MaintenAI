# MaintenAI – API Security (Phases 2.1–2.3: authentication, authorization, company & equipment management)

FastAPI · PyJWT (HS256) · Argon2id · PostgreSQL RLS

This document covers how clients authenticate, how sessions are kept and revoked, how
company access is decided, and what a production deployment must provide. Storage
details (tables, functions, RLS) are in [database.md §10](database.md#10-authentication-storage-migration-0010).

---

## 1. Endpoints

All under `/api/v1`. Errors are `application/problem+json` (§9).

| Method & path | Auth | Purpose |
|---|---|---|
| `POST /auth/register` | – (origin-checked, IP rate-limited) | Create an account. Does not sign in |
| `POST /auth/login` | – (origin-checked, rate-limited) | Verify credentials; returns access token, sets refresh + CSRF cookies |
| `POST /auth/refresh` | refresh cookie + `X-CSRF-Token` | Rotate refresh token, new access token |
| `POST /auth/logout` | refresh cookie + `X-CSRF-Token`, and/or bearer | Revoke this session; clear cookies. Idempotent |
| `POST /auth/logout-all` | bearer | Revoke every session of the user |
| `GET /me` | bearer | Current user |
| `POST /me/password` | bearer | Change password; revokes all *other* sessions |
| `GET /me/companies` | bearer | Company picker (memberships, incl. disabled) |
| `POST /companies` | bearer | Create a company; caller becomes Company Administrator |
| `GET /companies/{company_id}/context` | bearer + verified membership | Role and permission codes in that company |
| `GET` / `PATCH /companies/{company_id}` | `company.view` / `company.manage` | Profile and settings (§12) |
| `GET /companies/{company_id}/members[/{membership_id}]` | `user.view` | Members with roles; paginated, filter by status/role, search |
| `PATCH /companies/{company_id}/members/{membership_id}` | `user.manage` | Assign role, disable / re-enable |
| `GET` / `POST /companies/{company_id}/invitations` | `user.manage` | List / create invitations |
| `POST /companies/{company_id}/invitations/{id}/revoke` | `user.manage` | Revoke a pending invitation |
| `POST /invitations/accept` | bearer | Join a company with an invitation token |
| `GET /companies/{company_id}/roles[/{role_id}]` | `user.view` | Roles with permissions and member counts |
| `POST` / `PATCH` / `DELETE /companies/{company_id}/roles[/{role_id}]` | `role.manage` | Custom roles |
| `GET /permissions` | bearer | Permission catalogue |
| `GET` / `POST /companies/{company_id}/departments`, `GET` / `PATCH .../{id}`, `POST .../{id}/archive\|restore` | `equipment.view` / `department.manage` | Departments (§13) |
| same under `/equipment-categories` | `equipment.view` / `equipment.manage` | Equipment categories |
| `GET` / `POST /companies/{company_id}/equipment`, `GET` / `PATCH .../{id}`, `POST .../{id}/archive\|restore` | `equipment.view` / `equipment.manage` | Equipment register |
| `GET .../equipment/by-qr/{qr_token}` | `equipment.view` | Resolve a scanned QR code |
| `GET .../equipment/{id}/qr`, `POST .../qr/regenerate` | `equipment.view` / `equipment.manage` | QR image (SVG/PNG), new token |
| `GET` / `POST .../equipment/{id}/documents`, `PATCH` / `DELETE .../documents/{doc}`, `GET .../documents/{doc}/content` | `equipment.view` / `equipment.manage` | Documents |
| `GET .../equipment/{id}/history` | `equipment.view` + `work_order.view` | Maintenance history with totals (§14) |
| `GET` / `POST /companies/{company_id}/maintenance-requests`, `GET` / `PATCH .../{id}` | `maintenance_request.view` / `.create`; edit: requester or reviewer | Maintenance requests (§14) |
| `POST .../maintenance-requests/{id}/review\|approve\|reject` | `maintenance_request.review` | Review workflow |
| `POST .../maintenance-requests/{id}/convert` | `maintenance_request.review` + `work_order.create` | Create the work order |
| `GET` / `POST .../maintenance-requests/{id}/attachments`, `GET .../{att}/content`, `DELETE .../{att}` | `maintenance_request.view`; change: requester or reviewer | Photos / documents |
| `GET` / `POST /companies/{company_id}/work-orders`, `GET` / `PATCH .../{id}` | `work_order.view` / `.create` / `.manage` | Work orders |
| `POST .../work-orders/{id}/status` | `work_order.manage`, or `work_order.execute` + assigned | Start / hold / resume / complete / cancel |
| `POST` / `DELETE .../work-orders/{id}/assignments[/{membership_id}]` | `work_order.assign` | Technician assignments |
| `GET` / `POST` / `PATCH` / `DELETE .../work-orders/{id}/tasks[/{task}]` | view; tick: manage or assigned executor; edit: `work_order.manage` | Checklist |
| `GET` / `POST` / `PATCH .../work-orders/{id}/comments[/{c}]` | view; post: creator, manager or assigned; edit: author | Comments |
| `GET` / `POST` / `PATCH .../work-orders/{id}/interventions[/{i}]` | view; record: `intervention.record` + manage or assigned | Interventions |
| `GET` / `POST /companies/{company_id}/maintenance-plans`, `GET` / `PATCH` / `DELETE .../{id}`, `PUT .../{id}/tasks`, `POST .../{id}/activate\|deactivate` | `maintenance_plan.view` / `.manage` | Preventive plans |
| `POST .../maintenance-plans/{id}/generate`, `POST .../maintenance-plans/generate-due` | `maintenance_plan.manage` + `work_order.create` | Generate preventive work orders |
| `GET/POST/PATCH .../spare-parts[/{id}]`, `.../archive`, `.../restore` | `spare_part.view` / `spare_part.manage` | Spare parts register |
| `GET/POST .../spare-parts/{id}/transactions` | `spare_part.view` / + `inventory.transact` | Stock ledger and manual movements |
| `GET/POST .../work-orders/{wo}/interventions/{iid}/parts` | `work_order.view` / `intervention.record` (+ assigned) | Parts used on an intervention |
| `GET/POST/PATCH .../equipment/{eid}/downtime[/{id}]` | `equipment.view` / + `work_order.manage` | Downtime events |
| `GET .../dashboard` | `analytics.view` | KPIs |
| `GET .../reports/*.csv` | `report.export` + `work_order.view` or `spare_part.view` | CSV exports |

Interactive documentation: `/api/v1/docs` (disabled when `MAINTENAI_ENVIRONMENT=production`).

---

## 2. Tokens and sessions

| | Access token | Refresh token |
|---|---|---|
| Form | JWT, HS256, algorithm pinned on decode | 256-bit opaque random string |
| Lifetime | 15 min (`ACCESS_TOKEN_TTL_SECONDS`) | idle 14 days, absolute 30 days per session |
| Where | response body → frontend memory only (never localStorage) | `HttpOnly` cookie, never in a body, never readable by JS |
| Stored server-side | no | SHA-256 hash only |
| Claims | `iss`, `aud`, `sub` (user), `sid` (session), `jti`, `typ=access`, `iat`, `nbf`, `exp` — all required | – |

**Identity comes only from the verified token.** `sub` and `sid` are the only inputs used
to identify the caller; nothing in a body, query or header can change them.

**Immediate revocation.** Every authenticated request also checks
`app.auth_session_is_active(sid)` in the same transaction as the request's work. Logout,
logout-all, password change and reuse detection therefore take effect on the next
request, not when the access token expires. Cost: one indexed lookup per request.

**Rotation and reuse detection.** Each refresh consumes the presented token and issues
a new one in the same session.

* Same token presented again within `REFRESH_REUSE_GRACE_SECONDS` (10 s): `409
  refresh_conflict`, nothing revoked. This is the two-tabs race; the client should retry
  once (the browser already holds the newer cookie).
* Presented again later: treated as theft. **The whole session is revoked**
  (`reuse_detected`), the caller gets `401`, and the legitimate holder must sign in again.
* Concurrent refreshes are serialized by row locks in PostgreSQL: exactly one rotates.

**Passwords.** Argon2id (`t=3, m=64 MiB, p=4` by default); hashes are upgraded on the next
successful login when parameters change. 10–128 characters, not equal to the e-mail, no
leading/trailing whitespace; passwords are never trimmed or logged. Unknown e-mails are
verified against a dummy hash so timing does not reveal whether an account exists.

---

## 3. Cookies

| Cookie | Attributes | Content |
|---|---|---|
| `__Secure-mai_rt` | `HttpOnly; Secure; SameSite=Strict; Path=/api/v1/auth; Max-Age=idle TTL` | refresh token |
| `__Host-mai_csrf` | `Secure; SameSite=Strict; Path=/` (no Domain; readable by JS) | CSRF token |

* The refresh cookie is only sent to the auth endpoints, so it never accompanies data
  requests; data endpoints accept **only** bearer tokens.
* `__Host-` prevents a sibling subdomain from planting the CSRF cookie.
* With `MAINTENAI_COOKIE_SECURE=false` (local HTTP development only) the prefixes are
  dropped (`mai_rt`, `mai_csrf`) because browsers reject prefixed cookies without `Secure`.
  Production refuses to start with it disabled.

---

## 4. CSRF

Only `/auth/refresh` and `/auth/logout` act on cookies. They require:

1. **Signed double-submit token**: `X-CSRF-Token` must equal
   `HMAC(hmac_secret → "csrf" subkey, SHA-256(refresh token))`. The token changes with
   every rotation, is bound to the session, and cannot be computed without the server key.
   It is returned as `csrf_token` in login/refresh responses and in the readable cookie.
2. **Origin check** (also on `/auth/login` and `/auth/register`, against login CSRF):
   `Sec-Fetch-Site` must be `same-origin`, `same-site` or `none` when present, and
   `Origin` when present must be the API's own origin or an allowed CORS origin.
3. `SameSite=Strict` on both cookies.

A failed check returns `403 csrf_rejected` *before* the token is used: a rejected
request never consumes or revokes anything.

---

## 5. CORS

* `MAINTENAI_CORS_ORIGINS`: explicit comma-separated list. Wildcards are rejected at
  start-up; production requires `https://` origins. Empty = no cross-origin access.
* `allow_credentials=true`, methods GET/POST/PUT/PATCH/DELETE, headers `Authorization`,
  `Content-Type`, `X-CSRF-Token` only. Preflight cached 10 min.
* **Recommended deployment: same origin.** Serve the frontend and `/api` from one host
  through the reverse proxy; then CORS is not needed at all and the CSRF cookie is
  readable by the frontend.

---

## 6. Rate limiting

Application-level, stored in PostgreSQL (`auth_throttle`), so it works across workers and
restarts. Keys are HMACs of `scope:identifier`.

| Scope | Identifier | Counts | Default limit |
|---|---|---|---|
| `login_account` | lower-cased e-mail (existing or not) | failed logins | 5 per 15 min |
| `login_ip` | client IP | failed logins | 30 per 15 min |
| `register_ip` | client IP | every registration attempt | 10 per hour |
| `password_user` | user id | wrong current password | 5 per 15 min |

* When the limit is reached the key is blocked for `60 s × 2^level`, capped at 15 min;
  the level resets after a quiet window. **No permanent lockout** — an attacker can only
  delay a victim, never lock them out for good.
* Blocked requests get `429 too_many_attempts` with `Retry-After`. Login failures are
  always the same generic `401 invalid_credentials` (unknown e-mail, wrong password,
  inactive account); unknown e-mails are throttled exactly like real ones.
* A successful login resets the account counter only (not the IP counter).
* Counters are committed in their own transaction before the error is returned.

### Client IP and proxies

`X-Forwarded-For` is ignored unless the direct peer is in `MAINTENAI_TRUSTED_PROXIES`
(CIDRs). Then the right-most address that is not a trusted proxy is used, so a client
cannot escape by prepending fake hops. Set this to exactly your proxy/load-balancer
addresses; leaving it empty behind a proxy would make every user share the proxy's IP.

### Production: add reverse-proxy limits too

The application limits are per-identity and precise but cost a database round-trip.
Add coarse limits at the edge, e.g. nginx:

```nginx
limit_req_zone $binary_remote_addr zone=auth:10m rate=10r/m;
limit_req_zone $binary_remote_addr zone=api:10m  rate=20r/s;

server {
    listen 443 ssl;
    http2 on;
    # ... certificates ...
    add_header Strict-Transport-Security "max-age=63072000; includeSubDomains" always;

    location /api/v1/auth/ {
        limit_req zone=auth burst=20 nodelay;
        limit_req_status 429;
        proxy_set_header X-Forwarded-For $remote_addr;   # overwrite, do not append client data
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header Host $host;
        proxy_pass http://maintenai_api;
    }
    location /api/ {
        limit_req zone=api burst=50;
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header Host $host;
        proxy_pass http://maintenai_api;
    }
    location / { root /srv/maintenai-web; try_files $uri /index.html; }
}
server { listen 80; return 301 https://$host$request_uri; }
```

Run uvicorn with `--proxy-headers --forwarded-allow-ips=<proxy IP>` so the scheme is
correct, and set `MAINTENAI_TRUSTED_PROXIES` to the same address.

---

## 7. HTTPS requirements

* Production must be HTTPS end to end at the edge; plain HTTP only redirects.
* Settings enforce for `MAINTENAI_ENVIRONMENT=production`: `COOKIE_SECURE=true`, https
  CORS origins, `JWT_SECRET` and `HMAC_SECRET` each ≥ 32 bytes, distinct, not the
  development defaults. Generate with
  `python -c "import secrets; print(secrets.token_urlsafe(48))"`.
* HSTS is sent by the app in production and should also be set at the proxy.
* Rotating `JWT_SECRET` invalidates all access tokens (users refresh transparently);
  rotating `HMAC_SECRET` invalidates CSRF tokens (users must sign in again) and resets
  throttle counters.

Response headers on every response: `X-Content-Type-Options: nosniff`,
`Referrer-Policy: no-referrer`, `X-Frame-Options: DENY`; API responses add
`Cache-Control: no-store`.

---

## 8. Company access (authorization)

* Company-scoped routes are `/companies/{company_id}/...`. The id is a *request*, never
  trusted: `get_tenant_db` opens `tenant_session(user_id_from_token, company_id)`, which
  checks in PostgreSQL that the user, the company and the membership are all active,
  then loads role and permissions. Otherwise `403 company_access_denied` — identical for
  a company that does not exist, so ids cannot be probed.
* Order of checks: token valid (401) → session active (401) → membership (403) →
  permission (403 `permission_denied`, via `Depends(require_permission("code"))`).
* RLS enforces the same membership check inside every policy, so a route that forgot
  the dependency still sees no other tenant's data.

---

## 9. Errors

```json
{"type": "about:blank", "title": "Unauthorized", "status": 401,
 "detail": "Invalid e-mail or password.", "code": "invalid_credentials"}
```

| Status | `code` values |
|---|---|
| 401 | `not_authenticated`, `invalid_credentials`, `invalid_session` |
| 403 | `csrf_rejected`, `company_access_denied`, `permission_denied`, `invalid_current_password`, `privilege_escalation`, `cannot_modify_self`, `system_role_readonly`, `forbidden`, `maintenance_request_not_editable`, `work_order_not_assigned`, `not_comment_author`, `not_intervention_author` |
| 404 / 405 | `not_found`, `member_not_found`, `role_not_found`, `invitation_not_found`, `invitation_invalid`, `equipment_not_found`, `department_not_found`, `category_not_found`, `document_not_found`, `document_file_missing`, `maintenance_request_not_found`, `attachment_not_found`, `attachment_file_missing`, `work_order_not_found`, `assignment_not_found`, `task_not_found`, `comment_not_found`, `intervention_not_found`, `maintenance_plan_not_found`, `spare_part_not_found`, `downtime_not_found`, `method_not_allowed` |
| 400 | `http_error` (malformed multipart, too many parts), `invalid_content_length` |
| 413 / 415 | `request_too_large`, `file_too_large` / `unsupported_file_type` |
| 409 | `email_unavailable`, `refresh_conflict`, `already_exists`, `conflict`, `reference_error`, `last_admin`, `already_member`, `member_disabled`, `invitation_pending`, `invitation_not_pending`, `role_name_taken`, `role_in_use`, `asset_code_taken`, `equipment_archived`, `equipment_not_archived`, `department_name_taken`, `department_archived`, `department_in_use`, `category_*` (same set), `invalid_status_transition`, `maintenance_request_closed`, `maintenance_request_under_review`, `request_not_approved`, `work_order_closed`, `work_order_not_in_progress`, `already_assigned`, `maintenance_plan_inactive`, `maintenance_plan_in_use`, `maintenance_plan_already_active` / `_inactive`, `part_number_taken`, `spare_part_archived`, `spare_part_not_archived`, `insufficient_stock`, `negative_stock_present`, `opening_balance_exists`, `downtime_overlap` |
| 422 | `validation_error` (with `errors[]`), `password_unchanged`, `constraint_violation`, `invalid_value`, `unknown_role`, `unknown_permission`, `invalid_department`, `invalid_category`, `empty_file`, `file_extension_change`, `invalid_equipment`, `invalid_assignee`, `equipment_mismatch`, `timestamp_in_future`, `invalid_time_range`, `not_a_plan_occurrence`, `generation_horizon_exceeded`, `invalid_period`, `export_too_large`, `invalid_downtime`, `invalid_work_order` |
| 429 | `too_many_attempts` (+ `Retry-After`) |
| 500 | `internal_error` (details only in server logs) |

---

## 10. Transactions

* Data endpoints get their session from a dependency declared with `scope="function"`:
  the transaction **commits before the response is sent**. A commit failure produces an
  error response; a success response always means the data is stored.
* Auth services open their own short transactions:
  * **login**: throttle check + credential lookup (read) → Argon2 outside any transaction
    → on failure, counters committed, then 401 → on success, one transaction creates the
    session, resets the account counter, records the login, re-hashes if needed **and
    signs the access token**. Cookies are set only after that commit.
  * **refresh**: one transaction rotates the token and signs the new access token; if
    signing or the commit fails, the rotation rolls back and the presented token stays
    valid. Non-rotation outcomes (reuse → revocation) commit before the error is returned.
  * **password change**: verification outside the write transaction; the new hash and the
    revocation of other sessions commit together.
* Tested in `tests/api/test_transactions.py` with simulated commit and signing failures.

---

## 11. Known limitations / next steps

* **Registration reveals whether an e-mail is registered** (`409 email_unavailable`).
  Accepted for V1 (closed B2B onboarding, IP-rate-limited); e-mail verification and a
  uniform response can replace it when self-service sign-up opens.
* No e-mail verification, password reset flow, MFA or session listing UI yet
  (`password_reset_tokens` exists in the schema; endpoints are a later phase).
* Expired sessions and used refresh tokens are not purged automatically (see database.md).
* HS256 means every API instance holds the signing key; move to EdDSA/RS256 with key ids
  if tokens must be verified by other services.
* Access tokens remain *cryptographically* valid until expiry; they are rejected by the
  per-request session check, so any new endpoint **must** use `get_user_db`,
  `get_tenant_db` or an explicit `auth_session_is_active` check — `get_principal` alone
  only verifies the signature.
* Invitation e-mails are not sent yet (logging mailer); the inviter shares the link.
* A role referenced by any invitation (even accepted or revoked) cannot be deleted, because
  invitation history is kept and the application cannot delete invitations.
* The audit log has no read endpoint yet (`audit.view` exists; reporting is Phase 2.6).

---

## 12. Company management (Phase 2.2)

### Rules enforced by the services

| Rule | Where | Error |
|---|---|---|
| Company-scoped id in the path is verified on every request | `get_tenant_db` → `tenant_session` | 403 `company_access_denied` |
| Permission per endpoint (see §1) | `require_permission(...)` + RLS policies | 403 `permission_denied` |
| **No privilege escalation**: you can only assign, invite to, create, edit or delete roles whose permissions are a subset of yours, and only act on members whose role is a subset of yours | `services/authorization.py` | 403 `privilege_escalation` |
| You cannot change your own role or status | service | 403 `cannot_modify_self` |
| System roles are read-only | service + RLS (`NOT is_system`) | 403 `system_role_readonly` |
| At least one active Company Administrator | DB trigger (migration 0011) | 409 `last_admin` |
| IDs from another company behave as non-existent | RLS | 404 / 422 `unknown_role` |

Because user.manage and role.manage cannot be used to climb, they can safely be delegated
through custom roles (e.g. an HR role that manages technicians but not administrators).

Membership and role changes take effect on the member's **next request**: the tenant
context (role, permissions, membership status) is re-resolved from the database every
time, so no token or session needs to be revoked.

### Invitations

1. `POST /invitations` generates a 256-bit token (`secrets.token_urlsafe(32)`); only its
   SHA-256 is stored. The response carries `token` and, when `MAINTENAI_FRONTEND_URL` is
   set, `accept_url = <frontend>/invitations/accept#token=<token>`. The token sits in the
   URL **fragment**, so browsers never send it to servers or in `Referer` headers.
   It is shown **once**; it cannot be retrieved later (revoke and re-invite instead).
2. The mailer (`app/core/mailer.py`, overridable `get_mailer`) is called from a background
   task, i.e. only after the invitation has committed. The default `LoggingMailer` logs
   neither the token nor the address.
3. `POST /invitations/accept` (signed-in invitee) hashes the token and calls
   `app.accept_company_invitation`, which requires a pending, unexpired invitation
   addressed to the caller's e-mail in an active company. All failures return the same
   `404 invitation_invalid`.
4. Cannot invite an active member (`already_member`) or a disabled one
   (`member_disabled` — re-enable instead). One pending invitation per e-mail
   (`invitation_pending`); an *expired* pending one is revoked automatically.
5. Lifetime: `MAINTENAI_INVITATION_TTL_DAYS` (default 7), or `expires_in_days` (1–30).

### Audit

Every change writes an `audit_logs` row through `app.record_audit_event` (actor and
company from the verified context, client IP from §6): `company.updated`,
`member.updated`, `invitation.created`, `invitation.revoked`, `role.created`,
`role.updated`, `role.deleted`, with `{"field": {"from", "to"}}` changes. No-op updates
are not audited. Acceptance is recorded on the invitation itself (`accepted_at`,
`accepted_membership_id`) because the invitee has no membership until it succeeds.

### Company settings

V1 settings are the company's `timezone` (IANA, validated by a database trigger),
`default_language` (fr/en/ar) and `country`. `slug` (used in URLs) and `status`
(platform-admin) are not editable.

---

## 13. Equipment management (Phase 2.3)

### Register

* Equipment is **never deleted** (maintenance history must survive): `archive` /
  `restore`. Archived equipment stays readable but cannot be edited, receive documents or
  get a new QR token until restored.
* `asset_code` is unique per company, case-insensitive (`409 asset_code_taken`), limited
  to `[A-Za-z0-9._/-]`. `company_id`, `qr_token` and `archived_at` cannot be set by
  clients (extra fields are rejected).
* Department and category must exist in the same company **and be active**
  (`422 invalid_department` / `invalid_category`); the composite foreign keys enforce the
  same-company part in the database as well.
* Departments and categories are archived, not deleted; archiving is refused while
  active equipment belongs to them (`409 *_in_use`). Names are unique among active ones.
  Assigning equipment locks the group `FOR SHARE` until commit and archiving locks it
  `FOR UPDATE`, so a concurrent archive and assignment cannot leave active equipment in
  an archived group.
* Every write is audited (`equipment.*`, `department.*`, `category.*`,
  `equipment_document.*`).

### QR codes

* Each item has an opaque 192-bit `qr_token` (database default `app.new_opaque_token()`,
  regenerated with `secrets.token_urlsafe(24)`). It contains no information.
* The image encodes `<MAINTENAI_FRONTEND_URL>/scan/<company_id>/<qr_token>`, or
  `MAINTENAI:EQ:<company_id>:<qr_token>` when no frontend URL is configured.
* Resolving a token (`GET .../equipment/by-qr/{token}`) requires a signed-in member of
  that company with `equipment.view`; RLS limits the lookup to the company, so a label
  photographed by an outsider reveals nothing. Unknown and foreign tokens are both 404.
* `qr/regenerate` invalidates printed labels (lost or copied label).

### Documents

* Bytes live in a `Storage` backend (`app/core/storage.py`), metadata in
  `equipment_documents`. The default backend is the local filesystem
  (`MAINTENAI_STORAGE_LOCAL_PATH`, default `backend/var/storage`, git-ignored); an
  S3-compatible backend can implement the same protocol (`get_storage` dependency).
* Storage keys are generated by the server (`<company>/<equipment>/<random>`) and checked
  against a strict pattern, so client input never reaches a file path.
* Upload validation: extension allowlist (PDF, PNG, JPEG, WebP, TXT, CSV, DOC/DOCX,
  XLS/XLSX), **file signature must match the extension**, text files must not contain
  binary data, SVG/HTML/executables refused (`415`). The stored content type is derived by
  the server, never taken from the client. Size limit `MAINTENAI_DOCUMENT_MAX_BYTES`
  (25 MiB), enforced while streaming (`413`; the partial file is removed).
* File names are display-only: last path segment, control characters stripped, 255 chars.
  Renaming cannot change the file type: the new extension must stand for the stored
  content type (`422 file_extension_change`; `.jpg` <-> `.jpeg` is allowed), otherwise a
  verified `.txt` could be saved by users as `.html` or `.exe`.
* Request bodies (all endpoints, `app/core/body_limit.py`): JSON bodies are limited to
  `MAINTENAI_MAX_REQUEST_BYTES` (1 MiB), the upload route to the document limit plus
  64 KiB. A larger `Content-Length` is refused unread, and chunked bodies are counted as
  they arrive (`413 request_too_large`). One file and at most 4 small fields per upload
  (`400`). Configure the same limits and a body read timeout at the reverse proxy.
* FastAPI parses multipart bodies **before** dependencies run, so `app/core/upload_gate.py`
  checks the access token's signature and expiry (no database) before any multipart body
  is read: anonymous clients get `401` without the server reading or spooling their
  upload. Revocation, membership and permissions are still checked by the endpoint.
* The equipment row is **not** locked while the bytes are written; afterwards it is
  locked `FOR SHARE`, re-checked (archived meanwhile -> `409`, file removed) and kept
  locked until commit. A slow upload therefore never blocks edits or archiving.
* Downloads always use `Content-Disposition: attachment` (RFC 6266 `filename*`),
  `Content-Security-Policy: default-src 'none'; sandbox` and `nosniff`, so an uploaded
  file can never execute in the application's origin.
* Consistency: bytes are written first, then the row is inserted. If the request fails
  **or the commit fails**, a rollback hook (`on_rollback` in `api/deps.py`) deletes the
  file. On delete, the row is removed and the file is deleted by a background task that
  runs only after the commit. Residual risk: a process crash between the two steps can
  leave an orphan file (never an orphan row pointing at nothing); a periodic sweep
  comparing storage with `equipment_documents` should be added with the S3 backend.
* Not yet: virus scanning (recommended before opening uploads to many users), deeper
  content checks (TXT/CSV are checked for binary data in the first 16 bytes only;
  DOCX/XLSX accept any ZIP; DOC/XLS may carry macros, PDFs JavaScript, CSV formulas),
  rate limiting of uploads and QR rendering, and the equipment cover image
  (`equipment.image_storage_key` is unused; use a `photo` document). Deployment: set
  `statement_timeout` / `idle_in_transaction_session_timeout` for the application role.

---

## 14. Maintenance: requests, work orders, preventive plans (Phase 2.4)

No schema change: the tables, triggers, RLS policies and `app.create_work_order_from_plan`
come from migrations 0004/0005/0009. The API adds the workflow rules on top.

### Who can do what

* **Requests.** `maintenance_request.create` submits (equipment must be active and in the
  company; reviewers are notified). The requester may edit their request only while it is
  `submitted`; reviewers (`maintenance_request.review`) while it is open. Workflow:
  `submitted -> under_review -> approved -> converted`, `rejected` from any open status
  (reason required). `rejected` and `converted` are final. Conversion needs
  `maintenance_request.review` **and** `work_order.create`, and creates the work order and
  converts the request in one transaction. Additional work orders can reference an
  approved/converted request (same equipment enforced, `422 equipment_mismatch`).
* **Work orders.** `work_order.create` creates; assigning technicians on creation or later
  needs `work_order.assign`. Assignees must be **active** members holding
  `work_order.execute` or `work_order.manage` (`422 invalid_assignee`; a member of another
  company is never accepted). `work_order.manage` edits and may make any allowed status
  change. `work_order.execute` users act **only on work orders assigned to them**, and only
  start / hold / resume / complete (never cancel). The PostgreSQL policy
  `work_orders_update_authorized` enforces the same rule for every UPDATE (tested by a
  direct UPDATE as an unassigned technician: 0 rows). Because PostgreSQL also applies that
  policy to `SELECT ... FOR UPDATE`, the service checks the assignment *before* locking, so
  callers get `403 work_order_not_assigned` instead of a misleading 404.
* **Lifecycle.** `pending/assigned -> in_progress <-> on_hold -> completed`, cancel from any
  open status. `completed` requires a summary, `cancelled` a reason; both are final
  (`409 work_order_closed` / `invalid_status_transition`). `pending <-> assigned` follows
  the assignments. Every change is written by trigger to `work_order_status_history` with
  the actor (from the verified context) and the note (`app.status_change_note`,
  transaction-local, reset after each change).
* **Checklist / comments / interventions.** Ticking checklist items and recording
  interventions require the work order to be in progress or on hold, and manage or
  assignment. Interventions also need `intervention.record`; recording one for someone
  else needs `work_order.manage`. Times may not be in the future (5 min tolerance) and
  must be ordered; costs are non-negative NUMERIC(12,2). Interventions are never deleted
  (no grant) and are editable only by their author or a manager while the work order is
  open. Comments: the work order's creator role (`work_order.create`), managers and
  assigned technicians; only the author edits.
* **Preventive plans.** `maintenance_plan.manage` creates / edits / (de)activates;
  generating also needs `work_order.create`. A plan with generated work orders cannot be
  deleted (history); deactivate it. Generation uses the idempotent database function
  (UNIQUE(plan_id, plan_due_date)), copies the checklist as a snapshot and assigns the
  plan's technician. Catch-up is bounded: only the latest missed occurrence of a plan is
  generated, and at most 31 days ahead, so a dormant daily plan cannot flood the backlog.
  `generate-due` is an API call for now; a scheduler is a deployment task.
* **Equipment history** (`equipment.view` + `work_order.view`) is derived from work
  orders, interventions and parts, and includes archived equipment.

### Notifications

In-app, through `app.create_notification` (recipient must belong to the company):
request submitted -> reviewers; technician assigned -> that technician; work order
completed -> its creator and the requester; preventive work order generated -> the plan's
technician (`preventive_maintenance_due` / `_overdue`). The actor is never notified of
their own action.

### Attachments

Request attachments use the same pipeline as equipment documents (`app/services/uploads.py`,
`app/api/uploads.py`): token checked before the multipart body is read, upload body limit,
allowlist + signature check, unlocked write then FOR SHARE re-check, file removed on
rollback, deletion after commit, downloads as sandboxed attachments.

### Not in this phase

Equipment downtime events (feed the Phase 2.6 availability KPIs),
a background scheduler for `generate-due`, and e-mail notifications.

## 15. Inventory: spare parts and stock ledger (Phase 2.5)

Endpoints: `/companies/{cid}/spare-parts` (list, create, get, patch, archive, restore,
`GET`/`POST /{id}/transactions`) and
`/work-orders/{wo}/interventions/{iid}/parts` (`GET`/`POST`).

### Stock integrity

- `quantity_on_hand` is never written by the API. Every change is an append-only row in
  `inventory_transactions`; the `trg_inventory_transaction_apply` trigger applies it and
  records `balance_after`. The app role has no UPDATE right on the column.
- Movements lock the part row (`SELECT ... FOR UPDATE`) before the stock check, so two
  concurrent withdrawals cannot both pass (covered by a threaded test). The
  `ck_spare_parts_stock_not_negative` CHECK is the last line of defence and also maps to
  `409 insufficient_stock`.
- Negative stock is allowed only on parts flagged `allow_negative_stock`, which needs
  `company.manage` (administrators). It cannot be switched off while stock is negative
  (`409 negative_stock_present`).
- Manual types: `opening_balance` (only when the part has no movement yet), `receipt`
  (optional `unit_cost`, `update_unit_cost`), `return` (optional `work_order_id`, which must
  belong to the tenant) and signed `adjustment` (a note is mandatory). `consumption` is only
  created by using a part on an intervention.
- Parts with history are archived, never deleted; archived parts accept no movement or use.

### Who can do what

| Action | Permission |
|---|---|
| List / read parts and ledger | `spare_part.view` |
| Create, edit, archive, restore | `spare_part.manage` (+ `inventory.transact` for `opening_quantity`) |
| Record a movement | `spare_part.view` + `inventory.transact` |
| Use parts on an intervention | `intervention.record`, and the technician must be assigned (managers: `work_order.manage`); work order `in_progress` / `on_hold` |

Parts used snapshot the unit cost (`unit_cost_snapshot`) through a trigger, which also
writes the consumption ledger row. Later price changes do not alter recorded costs.
`parts_cost` appears on interventions and in the equipment history totals.

### Low-stock alerts

When a movement takes an active part from above its `minimum_stock` to at or below it,
holders of `spare_part.manage` receive a `low_stock` notification. `?low_stock=true` lists
parts currently at or below their minimum.

All writes are audited (`spare_part.*`, `inventory.<type>`, `intervention.part_used`).

## 16. Reporting: dashboard, downtime, CSV exports (Phase 2.6)

Endpoints: `GET /companies/{cid}/dashboard`, `GET /companies/{cid}/reports/{work-orders,
interventions, spare-parts, inventory-transactions}.csv`, and
`/companies/{cid}/equipment/{eid}/downtime` (`GET`, `POST`, `PATCH /{id}`).

### Tenant scoping

All figures are plain SQL aggregates run in the tenant session, so RLS restricts every
table to the current company; no query takes a company id from the request. The company
id in the URL is checked against the caller's membership first, as everywhere else.

### Periods

`from` / `to` are calendar dates in the company time zone (`from` 00:00 to the day after
`to` 00:00). Default: the 30 days ending today. More than 366 days, or `from` after `to`,
is `422 invalid_period`.

### Dashboard (`analytics.view`)

Snapshot figures (now): open work orders by status, overdue work orders, requests
awaiting review, plans overdue / due in 7 days, low-stock parts, stock value, technician
open workload. Flow figures (period): work orders created / completed / cancelled,
preventive compliance (preventive work orders due in the period up to now, cancelled
excluded, completed by their due time), MTTR (corrective, `started_at` -> `completed_at`),
mean response time (`created_at` -> `started_at`), downtime clipped to the period,
availability (`1 - downtime / (active equipment x elapsed hours)`), MTBF
(`(equipment hours - unplanned downtime) / corrective work orders`), intervention costs
(labour, other, parts at their snapshot cost), top 5 equipment by corrective work orders.

### Downtime events

Record / edit: `equipment.view` + `work_order.manage`; list: `equipment.view`. Intervals
of one equipment item cannot overlap (exclusion constraint -> `409 downtime_overlap`), so
availability never double counts. No future times, `ended_at` after `started_at`, and a
linked work order must be on the same equipment. No DELETE (no grant): events are
corrected by editing. Audited (`downtime.recorded`, `downtime.updated`).

### CSV exports (`report.export` + the data's view permission)

Work orders and interventions also need `work_order.view`; spare parts and the stock
ledger need `spare_part.view` (so a role given `report.export` alone exports nothing).

* Formula injection: text cells starting with `=`, `+`, `-`, `@`, TAB or CR are prefixed
  with `'`; numeric cells stay numeric.
* UTF-8 with BOM, CRLF, `Content-Disposition: attachment`, `Cache-Control: no-store`.
  Times are in the company time zone.
* At most 50,000 rows (`422 export_too_large`: choose a shorter period). Built in memory
  inside the request transaction, so the export is a consistent snapshot.
* Every export is audited (`report.exported` with the report, period and row count).

### Not in this phase

Department / equipment filters on the dashboard, scheduled or e-mailed reports, and
PDF exports.

