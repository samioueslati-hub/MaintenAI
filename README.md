# MaintenAI

Multi-tenant CMMS for manufacturing SMEs. **Current state: backend API** (FastAPI on
PostgreSQL with row-level security): authentication, company management, equipment
register with QR codes and documents, and maintenance (requests, work orders,
assignments, interventions, preventive plans, equipment history), inventory (spare
parts, stock ledger, parts used, low-stock alerts) and reporting (dashboard KPIs,
downtime events, CSV exports). **Frontend** (React, `frontend/`): sign-in, company
picker and the KPI dashboard; see [frontend/README.md](frontend/README.md). No IoT
ingestion or AI features yet.

Full schema reference: [docs/database.md](docs/database.md). API security and
authorization rules: [docs/api-security.md](docs/api-security.md).

## Prerequisites

* Docker (with Compose)
* [uv](https://docs.astral.sh/uv/) and Python ≥ 3.12

## Quick start

```powershell
# 1. Configuration: copy, then replace every CHANGE_ME (use the same passwords in both files)
Copy-Item .env.example .env
Copy-Item backend/.env.example backend/.env

# 2. PostgreSQL 18.7 (pinned by digest). First start creates the roles and database.
docker compose up -d

# 3. Python dependencies
cd backend
uv sync

# 4. Schema and reference data (runs as the schema owner)
uv run alembic upgrade head
uv run python -m app.db.seed

# 5. Tests (create/drop their own database; run as the application role)
uv run pytest
```

If you change the role passwords in `.env` after the first `docker compose up`, recreate the
volume (`docker compose down -v`) – init scripts only run on an empty volume.

## Layout

```
docker-compose.yml               PostgreSQL 18.7 (pinned)
docker/postgres/initdb/          creates maintenai_owner / maintenai_app / maintenai_security
docs/database.md                 relationships, RLS policies, grants, triggers, functions
docs/api-security.md             authentication, sessions, CSRF/CORS, rate limiting, HTTPS
backend/
  app/core/config.py             environment settings (MAINTENAI_*)
  app/db/base.py                 declarative base, mixins, naming convention, tenant FK helpers
  app/db/session.py              engine, session, transaction-local tenant context, pool guard
  app/db/tenant.py               tenant_session / user_session / anonymous_session
  app/db/seed.py, seed_data.py   permission catalogue and system role templates
  app/core/                      errors (problem+json), security (Argon2, JWT, HMAC), client IP,
                                 mailer interface, file storage, upload validation
  app/models/                    identity, equipment, maintenance, work_orders, inventory,
                                 notifications (+audit), iot, auth (sessions, throttle)
  app/schemas/                   Pydantic request/response models
  app/repositories/              data access (no transactions, no authorization decisions)
  app/services/                  business logic and transaction boundaries
  app/api/                       dependencies (identity, scoped DB sessions, permissions, CSRF),
                                 cookies, v1 routes
  app/main.py                    ASGI app factory (CORS, security headers, error handlers)
  alembic/versions/0001..0011    migrations (see below)
  tests/                         database test suite; tests/api/ HTTP test suite
  scripts/autogen_groups.py      helper used once to generate 0002-0008 per table group
```

## Migrations

| Rev | Content |
|---|---|
| 0001 | DB privileges, `app` schema, pgcrypto + btree_gist, context helpers |
| 0002 | identity & RBAC tables; tenant-resolution, registration, company provisioning, invitation, reference functions |
| 0003 | departments, categories, equipment, documents |
| 0004 | maintenance requests (+history, attachments), plans, plan tasks; triggers |
| 0005 | work orders (+history, assignments, tasks, comments), interventions, downtime; plan generation |
| 0006 | spare parts, intervention parts, inventory ledger; stock triggers |
| 0007 | notifications, audit logs; their writer functions |
| 0008 | IoT devices, sensors, measurements, anomaly alerts |
| 0009 | RLS enable/force + policies, grants, `updated_at` triggers |
| 0010 | login sessions, rotating refresh tokens, login throttling (additive; RLS forced, definer functions only) |
| 0011 | invitation policies gated on `user.manage`; trigger keeping one active Company Administrator |

Migrations must run as `maintenai_owner` (`MAINTENAI_MIGRATION_DATABASE_URL`); `env.py`
refuses to run as the application role. Downgrade to `base` is supported and tested.

## Running the API

```bash
cd backend
uv run uvicorn app.main:app --reload          # http://localhost:8000/api/v1/docs
```

For local HTTP development set `MAINTENAI_COOKIE_SECURE=false` and
`MAINTENAI_CORS_ORIGINS=http://localhost:5173` (your frontend dev server) in
`backend/.env`. Production settings and the reverse-proxy setup are in
[docs/api-security.md](docs/api-security.md).

## Using the database from backend code

```python
from app.db.tenant import tenant_session, current_tenant

# user_id: from a verified JWT. company_id: whatever the client asked for - verified here.
with tenant_session(user_id, requested_company_id, require="work_order.create") as db:
    ctx = current_tenant(db)          # membership, role, permissions
    db.add(WorkOrder(equipment_id=..., title="...", work_type="corrective"))
    # company_id is stamped from ctx; RLS rejects anything outside the tenant
```

Raises `TenantAccessDenied` if the user has no active membership in an active company,
`PermissionDenied` if the role lacks the permission.

## Security model in one paragraph

The application connects as `maintenai_app` (no superuser, no BYPASSRLS, owns nothing).
Each transaction sets `app.current_user_id` / `app.current_company_id` with `SET LOCAL`;
every RLS policy uses `app.current_company_id()`, which re-verifies that the user, the
company and the membership are active. Composite `(company_id, id)` foreign keys make
cross-tenant references impossible, column-level grants make `company_id` immutable,
history tables are append-only, and stock changes only through the inventory ledger.
Details and limitations: [docs/database.md](docs/database.md).
