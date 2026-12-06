# MaintenAI – API Security (Phase 2.1: authentication & authorization)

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
| 403 | `csrf_rejected`, `company_access_denied`, `permission_denied`, `invalid_current_password`, `forbidden` |
| 404 / 405 | `not_found`, `method_not_allowed` |
| 409 | `email_unavailable`, `refresh_conflict`, `already_exists`, `conflict`, `reference_error` |
| 422 | `validation_error` (with `errors[]`), `password_unchanged`, `constraint_violation`, `invalid_value` |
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
* Member management, invitations over HTTP and role editing are Phase 2.2.
