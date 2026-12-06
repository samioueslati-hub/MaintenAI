# MaintenAI – Database Reference (v1 foundation)

PostgreSQL 18.7 · SQLAlchemy 2.0 · Alembic · psycopg 3

This document is the maintenance guide for the schema: what each table is for, how
tenants are isolated, and every trigger, function, policy, grant and important
constraint. **Read "Adding a table" before writing a migration.**

Authentication storage (migration 0010) is described in §10, company management guards
(migration 0011) in §11; the HTTP side of
authentication is in [api-security.md](api-security.md).

---

## 1. Conventions

| Topic | Rule |
|---|---|
| Primary keys | `uuid DEFAULT uuidv7()` (time-ordered → compact B-tree indexes) |
| Timestamps | `timestamptz`. `created_at DEFAULT now()`. `updated_at` maintained by trigger `trg_<table>_updated_at` |
| Money | `NUMERIC(12,2)`; sensor values `NUMERIC(14,4)` |
| Enumerations | `varchar` + `CHECK (col IN (...))`, named `ck_<table>_<col>_valid`. Python `StrEnum`s in `app/models/*` are the source of truth |
| Constraint names | `pk_`, `fk_`, `uq_`, `ix_`, `ck_` naming convention (`app/db/base.py`), so migrations are stable |
| Soft delete | `archived_at` on departments, equipment categories, equipment, spare parts; `is_active` on plans/sensors; `status` on memberships, companies, devices |
| History | FKs from history-bearing rows are `ON DELETE RESTRICT`; status history, inventory ledger, intervention parts and audit log are append-only (no UPDATE/DELETE grant) |
| Tenant key | Every company-owned table has `company_id NOT NULL` and (when referenced) `UNIQUE (company_id, id)` |

### Composite tenant foreign keys

Children reference parents with `(company_id, parent_id) → parent(company_id, id)`.
A row can therefore only point at a parent **of the same company**, even if application
code is wrong. Optional references use `MATCH SIMPLE` (a NULL `parent_id` disables the
check). Only `RESTRICT`/`CASCADE` are used: `SET NULL` would also null `company_id`.

---

## 2. Entity relationships

```mermaid
erDiagram
    USERS ||--o{ COMPANY_MEMBERSHIPS : "joins"
    COMPANIES ||--o{ COMPANY_MEMBERSHIPS : "has"
    ROLES ||--o{ COMPANY_MEMBERSHIPS : "assigned (1 per membership)"
    COMPANIES ||--o{ ROLES : "owns"
    SYSTEM_ROLE_TEMPLATES ||--o{ ROLES : "copied into (system roles)"
    ROLES ||--o{ ROLE_PERMISSIONS : grants
    PERMISSIONS ||--o{ ROLE_PERMISSIONS : defines
    SYSTEM_ROLE_TEMPLATES ||--o{ SYSTEM_ROLE_TEMPLATE_PERMISSIONS : lists
    COMPANIES ||--o{ COMPANY_INVITATIONS : issues
    USERS ||--o{ PASSWORD_RESET_TOKENS : requests

    COMPANIES ||--o{ DEPARTMENTS : owns
    COMPANIES ||--o{ EQUIPMENT_CATEGORIES : defines
    DEPARTMENTS |o--o{ EQUIPMENT : contains
    EQUIPMENT_CATEGORIES |o--o{ EQUIPMENT : classifies
    EQUIPMENT ||--o{ EQUIPMENT_DOCUMENTS : has

    EQUIPMENT ||--o{ MAINTENANCE_REQUESTS : receives
    COMPANY_MEMBERSHIPS ||--o{ MAINTENANCE_REQUESTS : submits
    MAINTENANCE_REQUESTS ||--o{ MAINTENANCE_REQUEST_STATUS_HISTORY : "status changes"
    MAINTENANCE_REQUESTS ||--o{ MAINTENANCE_REQUEST_ATTACHMENTS : has
    EQUIPMENT ||--o{ MAINTENANCE_PLANS : has
    MAINTENANCE_PLANS ||--o{ MAINTENANCE_PLAN_TASKS : contains

    EQUIPMENT ||--o{ WORK_ORDERS : receives
    MAINTENANCE_REQUESTS |o--o{ WORK_ORDERS : "creates (0..n)"
    MAINTENANCE_PLANS |o--o{ WORK_ORDERS : "generates (1 per due date)"
    WORK_ORDERS ||--o{ WORK_ORDER_STATUS_HISTORY : "status changes"
    WORK_ORDERS ||--o{ WORK_ORDER_ASSIGNMENTS : assigns
    COMPANY_MEMBERSHIPS ||--o{ WORK_ORDER_ASSIGNMENTS : performs
    WORK_ORDERS ||--o{ WORK_ORDER_TASKS : "checklist snapshot"
    WORK_ORDERS ||--o{ WORK_ORDER_COMMENTS : has
    WORK_ORDERS ||--o{ INTERVENTIONS : records
    EQUIPMENT ||--o{ EQUIPMENT_DOWNTIME_EVENTS : "is down"
    WORK_ORDERS |o--o{ EQUIPMENT_DOWNTIME_EVENTS : explains

    SPARE_PARTS ||--o{ INTERVENTION_PARTS : "used in"
    INTERVENTIONS ||--o{ INTERVENTION_PARTS : consumes
    SPARE_PARTS ||--o{ INVENTORY_TRANSACTIONS : ledger
    INTERVENTION_PARTS ||--o| INVENTORY_TRANSACTIONS : "auto consumption"
    WORK_ORDERS |o--o{ INVENTORY_TRANSACTIONS : references

    COMPANY_MEMBERSHIPS ||--o{ NOTIFICATIONS : receives
    COMPANY_MEMBERSHIPS |o--o{ AUDIT_LOGS : performs

    EQUIPMENT ||--o{ IOT_DEVICES : "monitored by"
    IOT_DEVICES ||--o{ SENSORS : contains
    SENSORS ||--o{ SENSOR_MEASUREMENTS : produces
    EQUIPMENT ||--o{ ANOMALY_ALERTS : "monitored for"
    SENSORS |o--o{ ANOMALY_ALERTS : triggers
    WORK_ORDERS |o--o{ ANOMALY_ALERTS : "confirms"
```

### Differences from ERD v1.0 (approved additions)

| Addition | Why |
|---|---|
| `maintenance_request_status_history`, `work_order_status_history` | FR-06/FR-09: every status change recorded; feeds MTTR |
| `work_order_comments` | FR-09 "Add comments" |
| `equipment_downtime_events` | Availability/downtime KPIs need a recorded source |
| `company_counters` | Concurrency-safe per-company references (`WO-2026-000042`) |
| `company_invitations`, `password_reset_tokens` | FR-01 invitations and password reset (hashes only) |
| `maintenance_request_attachments` | FR-06 optional photo/document |
| `system_role_templates`, `system_role_template_permissions` | Blueprint for system roles copied into each company |
| `role_permissions.company_id` | Needed for RLS and the composite FK to `roles` |
| Renamed FKs: `requested_by` → `requested_by_membership_id`, `created_by` → `created_by_membership_id`, `performed_by` → `performed_by_membership_id` | Make it explicit that actors are *memberships* (user-in-company), not users |
| Extra columns | equipment `location/description/image_storage_key`; work order `title/description/completion_summary/cancelled_at/plan_due_date`; plan `description/assigned_membership_id`; spare part `description/storage_location/allow_negative_stock/archived_at`; inventory `intervention_part_id/unit_cost/balance_after/note/created_by_membership_id`; interventions `failure_symptoms`; sensors `name/is_active`; anomaly alerts `status/evidence/recommended_action/work_order_id/...`; IoT devices `credential_hash` |
| `sensor_measurements.device_id` | Composite FK `(company_id, device_id, sensor_id) → sensors(company_id, device_id, id)` guarantees the sensor belongs to that device |

### Business rules and where they are enforced

| Rule | Enforcement |
|---|---|
| One user, many companies; membership carries the role | `UNIQUE (company_id, user_id)` on `company_memberships`; `role_id` composite FK |
| Requests and work orders are separate; a request → many WOs | `work_orders.request_id` nullable FK, no uniqueness |
| Plans generate recurring WOs without duplicates | `uq_work_orders_plan_occurrence` = UNIQUE `(plan_id, plan_due_date)` WHERE plan_id IS NOT NULL; `app.create_work_order_from_plan()` is idempotent |
| Generated WOs keep a checklist snapshot | `app.create_work_order_from_plan()` copies tasks into `work_order_tasks`; `source_plan_task_id` has **no FK** on purpose |
| Every intervention belongs to a work order | `interventions.work_order_id NOT NULL` + composite FK |
| Parts consumption creates inventory transactions | trigger `trg_intervention_parts_consume` |
| WO status changes are traceable | trigger `trg_work_orders_status_history` (SECURITY DEFINER) |
| Measurements tied to registered devices & sensors | composite FK on `sensor_measurements` |
| Asset codes unique within a company | `uq_equipment_company_id_asset_code_lower` (case-insensitive) |
| Equipment with history cannot be deleted | `ON DELETE RESTRICT` from every child; archive via `archived_at` |
| Completed WOs need a summary | `ck_work_orders_completed_requires_summary` |
| No negative stock unless allowed | `ck_spare_parts_stock_not_negative` = `allow_negative_stock OR quantity_on_hand >= 0` |
| Passwords never plain text | `ck_users_password_hash_format` (modular-crypt `$…`, ≥ 50 chars) |
| Downtime not double-counted | exclusion constraint `ex_equipment_downtime_events_no_overlap` (btree_gist) |

Maintenance history is **derived** (no extra table): for one equipment, join
`work_orders` → `interventions` → `intervention_parts` and `work_order_status_history`.
Archived equipment keeps all of it. See `tests/test_work_orders.py::test_maintenance_history_of_equipment`.

---

## 3. Database roles

| Role | Attributes | Purpose |
|---|---|---|
| `maintenai_owner` | LOGIN, CREATEDB, **not** superuser, **not** BYPASSRLS | Owns schema objects; runs Alembic and the seed. Tables use `FORCE ROW LEVEL SECURITY`, so the owner sees no tenant rows either |
| `maintenai_app` | LOGIN, nothing else | The only role the application uses. Owns nothing; DML via explicit grants; subject to RLS |
| `maintenai_security` | **NOLOGIN**, BYPASSRLS | Owns the SECURITY DEFINER functions only. Granted to `maintenai_owner` `WITH INHERIT FALSE, SET TRUE` so migrations can re-own / drop those functions via `SET LOCAL ROLE` without the owner silently inheriting its privileges |

### Bootstrapping roles (non-Docker environments)

Run as a superuser once per cluster (equivalent of `docker/postgres/initdb/01-roles.sh`):

```sql
CREATE ROLE maintenai_owner LOGIN CREATEDB NOSUPERUSER NOBYPASSRLS NOCREATEROLE PASSWORD '...';
CREATE ROLE maintenai_app   LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE PASSWORD '...';
CREATE ROLE maintenai_security NOLOGIN NOSUPERUSER BYPASSRLS NOCREATEDB NOCREATEROLE;
GRANT maintenai_security TO maintenai_owner WITH INHERIT FALSE, SET TRUE;
CREATE DATABASE maintenai OWNER maintenai_owner;
```

Migration 0001 then revokes `CONNECT`/`TEMPORARY` on the database from `PUBLIC`, grants
`CONNECT` to `maintenai_app`, and removes the default `EXECUTE`-to-`PUBLIC` on new functions.

---

## 4. Tenant context and row-level security

### How a request is scoped

1. The API (next phase) authenticates the JWT and obtains `user_id`. The client may send a
   *requested* `company_id`; it is **never trusted**.
2. `app.db.tenant.tenant_session(user_id, company_id, require=...)` opens a transaction and
   runs `set_config('app.current_user_id', …, true)` and `set_config('app.current_company_id', …, true)`
   (`true` = `SET LOCAL`, discarded at COMMIT/ROLLBACK).
3. It asks the database for `app.current_membership_id()`. NULL ⇒ `TenantAccessDenied`.
   Otherwise it loads the role and permission codes into a `TenantContext`; `require=` raises
   `PermissionDenied` if a code is missing.
4. Every RLS policy compares against **`app.current_company_id()`**, which re-verifies the
   pair on each query: active user + active company + active membership. A forged or stale
   company id yields NULL ⇒ zero rows / rejected writes.

### Why it cannot leak through the connection pool

* Settings are transaction-local; PostgreSQL clears them at transaction end.
* `after_begin` (session event) re-applies them at the start of every transaction of a
  context-bearing session, so an inner `commit()` is safe.
* A pool `checkin` hook resets both settings at session level before the connection is
  reused (defence against a future non-local `SET`).
* Works with PgBouncer in **transaction** pooling mode (no session state is relied on).
* Tested in `tests/test_tenant_context.py` with a one-connection pool.

### Context functions (schema `app`)

| Function | Kind | Returns |
|---|---|---|
| `current_user_id()` | invoker | raw `app.current_user_id` setting (uuid or NULL) |
| `requested_company_id()` | invoker | raw, **unverified** `app.current_company_id` setting |
| `current_membership_id()` | DEFINER | verified active membership id or NULL |
| `current_company_id()` | DEFINER | verified tenant id or NULL — used by every policy |
| `has_permission(code)` | DEFINER | whether the verified membership's role grants `code` |

Policies call them as `(SELECT app.current_company_id())` so PostgreSQL evaluates them
once per statement (InitPlan) instead of per row.

### Policies

All policies are `TO maintenai_app`. With `FORCE ROW LEVEL SECURITY`, any other role
without a policy (including the owner) sees nothing.

`VERIFIED` below means `company_id = (SELECT app.current_company_id())`.

| Table | Policy | Command | Rule |
|---|---|---|---|
| 24 standard tenant tables¹ | `tenant_isolation` | ALL | USING / WITH CHECK `VERIFIED` |
| `users` | `users_select` | SELECT | self, or member of the verified company |
| | `users_update_self` | UPDATE | `id = current_user_id()` |
| `companies` | `companies_select` | SELECT | verified tenant, or any company the user has a membership in (company picker) |
| | `companies_update` | UPDATE | verified tenant AND `company.manage` |
| `company_memberships` | `memberships_select_tenant` | SELECT | `VERIFIED` |
| | `memberships_select_own` | SELECT | `user_id = current_user_id()` |
| | `memberships_update` | UPDATE | `VERIFIED` AND `user.manage` |
| `roles` | `roles_select` | SELECT | `VERIFIED` |
| | `roles_insert/update/delete` | I/U/D | `VERIFIED` AND `NOT is_system` AND `role.manage` |
| `role_permissions` | `role_permissions_select` | SELECT | `VERIFIED` |
| | `role_permissions_insert/delete` | I/D | `VERIFIED` AND role is custom AND `role.manage` |
| `work_orders` | `work_orders_update_authorized` | UPDATE, **RESTRICTIVE** | `work_order.manage`, or `work_order.execute` AND assigned to the work order |
| `notifications` | `notifications_recipient` / `notifications_mark_read` | SELECT / UPDATE | `VERIFIED` AND `membership_id = current_membership_id()` |
| `audit_logs` | `audit_logs_select` | SELECT | `VERIFIED` AND `audit.view` |
| `company_invitations` (0011) | `invitations_select` / `invitations_update` | SELECT / UPDATE | `VERIFIED` AND `user.manage` |
| | `invitations_insert` | INSERT | `VERIFIED` AND `user.manage` AND `invited_by_membership_id = current_membership_id()` |

¹ `company_counters, departments, equipment_categories, equipment,
equipment_documents, maintenance_requests, maintenance_request_status_history,
maintenance_request_attachments, maintenance_plans, maintenance_plan_tasks, work_orders,
work_order_status_history, work_order_assignments, work_order_tasks, work_order_comments,
interventions, equipment_downtime_events, spare_parts, intervention_parts,
inventory_transactions, iot_devices, sensors, sensor_measurements, anomaly_alerts`.

Global tables without RLS: `permissions`, `system_role_templates`,
`system_role_template_permissions` (read-only reference data) and `password_reset_tokens`
(user-scoped; only SHA-256 token hashes are stored — see limitations).

Permission enforcement is primarily the backend's job (`tenant_session(require=...)`);
the policies above add a database backstop for the highest-risk operations.

---

## 5. Privileges (`maintenai_app`)

Defined in `alembic/versions/0009_security.py` (`APP_PRIVILEGES`). Principles:

* `UPDATE` is always granted **per column**. `id`, `company_id`, `created_at`,
  `updated_at` are never updatable; neither are `quantity_on_hand`, `reference`,
  `plan_id/plan_due_date`, `requested_by_membership_id`, `users.email/is_active/is_platform_admin`,
  `companies.slug/status`, `roles.is_system/template_key`.
* `spare_parts` `INSERT` excludes `quantity_on_hand` (stock starts at 0; use the ledger).
* Append-only for the app: `inventory_transactions`, `intervention_parts` (SELECT, INSERT);
  `*_status_history`, `audit_logs` (SELECT only — written by definer functions/triggers);
  `notifications` (SELECT, UPDATE `read_at`; created via `app.create_notification`).
* `company_memberships` has no INSERT/DELETE: memberships come only from
  `create_company_with_owner` and `accept_company_invitation`; removal = `status='disabled'`.
* `work_orders`, `maintenance_requests`, `interventions`: no DELETE (historical records).
* No `CREATE` on any schema, no `TEMPORARY`, owns no objects.

`maintenai_security` holds exactly what its functions touch (`SECURITY_PRIVILEGES`).
`EXECUTE` on every `app` function is revoked from `PUBLIC`; grants are explicit
(`APP_FUNCTIONS`, `SECURITY_FUNCTIONS`, `OWNER_FUNCTIONS`).

---

## 6. Functions

All functions pin `SET search_path = pg_catalog, pg_temp` and schema-qualify every
object, which neutralises search_path hijacking. SECURITY DEFINER functions are owned by
`maintenai_security` and validate the caller's context themselves.

| Function | Security | Caller | Behaviour |
|---|---|---|---|
| `register_user(email, password_hash, full_name, lang)` | DEFINER | app | Inserts a user (no tenant yet). Hash format enforced by CHECK |
| `get_login_user(email)` | DEFINER | app | Returns id, hash, flags for password verification. Never expose the hash |
| `create_company_with_owner(name, slug, country, tz, lang)` | DEFINER | app | Requires `current_user_id()` of an active user; creates company, copies system roles + permissions, adds the caller as Company Administrator |
| `accept_company_invitation(token_hash)` | DEFINER | app | Locks the invitation; requires unexpired, unrevoked, unaccepted, e-mail = caller's e-mail, active company. Single generic error for all failures |
| `next_reference(company, key, prefix)` | DEFINER | triggers | Verifies company = verified tenant; `INSERT … ON CONFLICT DO UPDATE … RETURNING` on `company_counters` (row-locked, gap-free under normal operation) |
| `create_notification(membership, type, title, …)` | DEFINER | app | Recipient must belong to the verified company |
| `record_audit_event(action, entity_type, entity_id, changes, ip)` | DEFINER | app | Actor and company taken from the verified context |
| `sync_system_roles()` | DEFINER | owner (seed) | Adds missing system roles, reconciles their permissions with templates, across all companies |
| `create_work_order_from_plan(plan, due_date)` | INVOKER | app | Idempotent; snapshots tasks; assigns the plan's technician; `due_at` = end of due day in company time zone |
| `new_opaque_token()` | INVOKER | default of `equipment.qr_token` | 192-bit URL-safe random token |
| `current_*`, `has_permission` | see §4 | policies, app | |
| auth session / throttle functions (0010) | DEFINER | app | see §10 |

---

## 7. Triggers

| Trigger | Table | When | Function | Effect |
|---|---|---|---|---|
| `trg_<table>_updated_at` | every table with `updated_at` | BEFORE UPDATE | `app.set_updated_at()` | `updated_at := now()` |
| `trg_companies_validate_timezone` | companies | BEFORE INSERT/UPDATE OF timezone | `app.validate_company_timezone()` | rejects unknown IANA zones |
| `trg_maintenance_requests_reference` | maintenance_requests | BEFORE INSERT | `app.assign_reference('maintenance_request','MR')` | always server-assigned `MR-YYYY-NNNNNN` |
| `trg_work_orders_reference` | work_orders | BEFORE INSERT | `app.assign_reference('work_order','WO')` | `WO-YYYY-NNNNNN` |
| `trg_maintenance_requests_status_history` | maintenance_requests | AFTER INSERT / UPDATE OF status | `app.trg_maintenance_request_status_history()` (DEFINER) | appends history with actor membership and optional note |
| `trg_work_orders_status_history` | work_orders | AFTER INSERT / UPDATE OF status | `app.trg_work_order_status_history()` (DEFINER) | same |
| `trg_inventory_transactions_apply` | inventory_transactions | BEFORE INSERT | `app.trg_inventory_transaction_apply()` (DEFINER) | re-checks tenant; atomically applies `quantity_change` to `spare_parts` (row lock) and sets `balance_after`; CHECK rejects overdraw |
| `trg_intervention_parts_snapshot_cost` | intervention_parts | BEFORE INSERT | invoker | fills `unit_cost_snapshot` from the part's current cost |
| `trg_company_memberships_requires_admin` (0011) | company_memberships | AFTER UPDATE OF role_id, status | `app.trg_company_requires_admin()` (DEFINER) | rejects a change that leaves the company without an active `company_admin` member (§11) |
| `trg_intervention_parts_consume` | intervention_parts | AFTER INSERT | invoker | inserts the `consumption` ledger row (→ stock trigger) |

Status-change notes: run `SELECT set_config('app.status_change_note', '<text>', true)` in
the same transaction before the status UPDATE.

Notes for maintainers:
* A client-supplied `reference` is overwritten by the trigger; the ORM object keeps the
  client value until refreshed.
* The stock trigger runs *before* the ledger row's own CHECKs; an invalid ledger row that
  would also overdraw reports the stock CHECK first. Either way nothing is persisted.
* Creating a trigger requires `EXECUTE` on its function, so migrations create the trigger
  **before** `ALTER FUNCTION … OWNER TO maintenai_security`.

---

## 8. Adding a table (checklist)

1. Model in `app/models/…` using `UUIDPrimaryKeyMixin`, `TenantMixin`, `TimestampMixin`;
   `tenant_key()` if it will be referenced; parents via `tenant_fk(...)`. Add to
   `MIGRATION_GROUPS` (or a new group).
2. `uv run alembic revision --autogenerate -m "..."`, review the output.
3. In the same migration, by hand:
   * `ALTER TABLE … ENABLE ROW LEVEL SECURITY; ALTER TABLE … FORCE ROW LEVEL SECURITY;`
   * `CREATE POLICY tenant_isolation … TO maintenai_app USING/WITH CHECK (company_id = (SELECT app.current_company_id()))`
   * minimal `GRANT`s to `maintenai_app` (UPDATE with a column list, never `company_id`)
   * `CREATE TRIGGER trg_<table>_updated_at …` if it has `updated_at`
4. New SECURITY DEFINER function: pin `search_path`, qualify everything, re-check the
   tenant, create dependent triggers first, then `OWNER TO maintenai_security`, then (as that
   role: `SET LOCAL ROLE maintenai_security`) `REVOKE … FROM PUBLIC` / `GRANT EXECUTE`.
5. `uv run pytest` — `tests/test_schema_guards.py` fails if RLS/policies are missing, if a
   function is executable by PUBLIC, or if a definer function is not hardened.

---

## 9. Known limitations

* **Trust boundary.** The database verifies that `(app.current_user_id, app.current_company_id)`
  is an active membership, but it trusts `app.current_user_id` itself: that value must come
  from a verified JWT. Code able to run arbitrary SQL as `maintenai_app` could set another
  member's user id. Never build SQL from user input; never expose a raw SQL path.
* **Platform Super Administrator** (`users.is_platform_admin`) has no database path yet:
  suspending companies, deactivating users and cross-tenant reporting need a dedicated,
  audited role or functions in the platform-admin phase.
* **System jobs** (preventive scheduler, low-stock notifier) need a design for running
  without a human membership: today `record_audit_event` and the history triggers record
  the acting membership, which is NULL for background work.
* `password_reset_tokens` has no RLS (only hashes are stored and lookups are by hash);
  revisit if token metadata becomes sensitive.
* Reference counters: a failed insert rolls the counter back with it, so references are
  normally gap-free. A gap can appear only when two generators race on the same plan
  occurrence (`ON CONFLICT DO NOTHING` path). The counter row is locked until commit, so
  work-order/request inserts of one company are serialised — fine at SME volumes, revisit
  if a single tenant creates many per second.
* `sensor_measurements` is a plain table; partitioning or TimescaleDB should be evaluated
  in the IoT phase once volumes are known.
* `equipment.image_storage_key` is not used by the API yet (Phase 2.3 stores photos as
  `equipment_documents` of type `photo`).
* Low-stock and preventive-due notifications are not generated by the database; the
  partial index `ix_spare_parts_low_stock` and `ix_maintenance_plans_due` support the job
  that will do it.

* Expired/revoked `auth_sessions` and `refresh_tokens` are not purged automatically yet
  (see §10); `auth_throttle` purges itself opportunistically.

---

## 10. Authentication storage (migration 0010)

Additive only: three new tables, one policy, nine functions. No existing table, policy,
grant, function or trigger is changed; downgrade to 0009 drops exactly these objects.

### Tables

| Table | Purpose | Key constraints |
|---|---|---|
| `auth_sessions` | one row per login (device). Revocation here invalidates the session's access tokens immediately | FK `user_id → users` ON DELETE CASCADE; `expires_at` = absolute lifetime; `revoked_reason` ∈ logout, logout_all, password_change, reuse_detected, admin; `revoked_at`/`revoked_reason` set together; partial index on active sessions per user |
| `refresh_tokens` | rotation chain of a session. Only the SHA-256 hex of the opaque token is stored | `token_hash` UNIQUE, length 64; `used_at` set on rotation; `replaced_by_id` self-FK (SET NULL); FK `session_id` CASCADE |
| `auth_throttle` | failure counters for rate limiting. `key_hash` = HMAC(server secret, scope:identifier): no raw e-mail or IP is stored | PK `(scope, key_hash)`; scope ∈ login_account, login_ip, register_ip, password_user; non-negative counters |

These tables are global (not tenant data): a login session belongs to a user, not to a
company.

### RLS and privileges

* RLS is **enabled and forced** on all three tables.
* `maintenai_app`: `SELECT` on `auth_sessions` only, through policy
  `auth_sessions_select_own` (`user_id = (SELECT app.current_user_id())`). No INSERT,
  UPDATE, DELETE or TRUNCATE on any of them; no access at all to `refresh_tokens` and
  `auth_throttle` — the application cannot read token hashes.
* `maintenai_security`: SELECT/INSERT/UPDATE on sessions and tokens,
  SELECT/INSERT/UPDATE/DELETE on throttle — exactly what the functions below need.
* Tested in `tests/test_auth_schema.py`.

### Functions (all `SECURITY DEFINER`, owner `maintenai_security`, `search_path` pinned, EXECUTE only for `maintenai_app`)

| Function | Behaviour |
|---|---|
| `create_auth_session(user, refresh_hash, refresh_exp, session_exp, user_agent, ip)` | Requires `user = app.current_user_id()` and an active user. Creates the session and its first refresh token atomically; token expiry capped at session expiry |
| `rotate_refresh_token(old_hash, new_hash, new_exp, grace)` → `(status, session_id, user_id)` | Locks token and session rows (`FOR UPDATE`). `invalid`: unknown hash, revoked/expired session or inactive user. `conflict`: token already rotated less than `grace` ago (concurrent tabs; nothing revoked). `reused_revoked`: rotated longer ago → **the whole session is revoked** (`reuse_detected`). `expired`: idle expiry passed. `rotated`: old token marked used, new token inserted (expiry capped at session expiry), `last_used_at` updated |
| `auth_session_is_active(session)` | True only for a non-revoked, non-expired session **of `app.current_user_id()`** whose user is active. Called on every authenticated request |
| `revoke_auth_session(session, reason)` | Only sessions of `app.current_user_id()` |
| `revoke_auth_session_by_refresh(hash, reason)` | Logout by cookie; only matches an unused, unexpired token (a stolen old token cannot be used to log someone out) |
| `revoke_user_sessions(except_session, reason)` | All sessions of `app.current_user_id()`, optionally keeping one (password change) |
| `auth_throttle_blocked_until(scopes[], keys[])` | Latest active block among the keys, or NULL |
| `auth_throttle_hit(scope, key, window, threshold, base_block, max_block)` | Counts an event; at the threshold blocks for `base × 2^level` (capped at `max_block`) and raises the level. The level resets after a full quiet window — **blocks are never permanent**. Opportunistically deletes ≤100 stale rows |
| `auth_throttle_reset(scope, key)` | Clears a key (successful login, successful password change) |

Maintenance note: nothing deletes expired/revoked sessions and used refresh tokens yet.
A periodic job (`DELETE … WHERE expires_at < now() - interval '30 days'`, run as the owner
or through a new definer function) should be added before production volumes grow.

---

## 11. Company management guards (migration 0011)

No table, column or grant changes. Downgrade restores the 0010 state exactly.

**Invitations are permission-gated.** Until 0010, `company_invitations` used the generic
`tenant_isolation` policy, so any member could read token hashes and create or revoke
invitations with direct SQL. 0011 replaces it with:

* `invitations_select`, `invitations_update`: verified tenant AND `user.manage`;
* `invitations_insert`: the same, AND `invited_by_membership_id` must be the caller's own
  membership (the inviter cannot be forged).

Acceptance is unaffected: `app.accept_company_invitation` is SECURITY DEFINER.

**A company always keeps an administrator.** `trg_company_memberships_requires_admin`
(AFTER UPDATE OF `role_id`, `status`, per row) calls `app.trg_company_requires_admin()`
(DEFINER, owner `maintenai_security`). When the old row was an active member holding the
system `company_admin` role, it takes a per-company transaction advisory lock
(`pg_advisory_xact_lock(hashtextextended('company_admins:<company>', 0))`) and then checks,
with a fresh snapshot, that at least one active `company_admin` member remains. Otherwise:
SQLSTATE `23514`, constraint name `company_requires_admin` (API: `409 last_admin`).

The lock makes concurrent changes safe: two administrators demoting each other at the
same moment are serialised, and the second transaction sees the first one's commit and
fails. Only the system `company_admin` role counts — a custom role with every permission
does not.

Not covered (no path in the application today): deactivating the user account
(`users.is_active`) of the last administrator, which is a future platform-admin action.
