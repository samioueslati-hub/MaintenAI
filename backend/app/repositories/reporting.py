"""Aggregate queries for the dashboard and CSV exports.

Plain SQL under the tenant's RLS: every table read here is already restricted to the
current company, so no query can see another tenant's rows. Period bounds are passed as
timestamps computed in the company time zone (``bounds``)."""

from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

ACTIVE = ("pending", "assigned", "in_progress", "on_hold")


def bounds(db: Session, date_from: date | None, date_to: date | None) -> dict[str, Any]:
    """Company time zone, today, and [t0, t1) for the given dates (defaults: last 30 days)."""
    row = db.execute(text("""
        WITH c AS (SELECT timezone AS tz, (now() AT TIME ZONE timezone)::date AS today
                   FROM companies WHERE id = app.current_company_id()),
             d AS (SELECT tz, today, coalesce(CAST(:t AS date), today) AS d_to FROM c),
             e AS (SELECT tz, today, d_to, coalesce(CAST(:f AS date), d_to - 29) AS d_from FROM d)
        SELECT tz, today, d_from, d_to, now() AS now,
               d_from::timestamp AT TIME ZONE tz AS t0,
               (d_to + 1)::timestamp AT TIME ZONE tz AS t1
        FROM e
    """), {"f": date_from, "t": date_to}).mappings().one()
    return dict(row)


_WORK_ORDERS = text("""
    SELECT
        count(*) FILTER (WHERE status = 'pending') AS pending,
        count(*) FILTER (WHERE status = 'assigned') AS assigned,
        count(*) FILTER (WHERE status = 'in_progress') AS in_progress,
        count(*) FILTER (WHERE status = 'on_hold') AS on_hold,
        count(*) FILTER (WHERE status IN :active AND due_at < :now) AS overdue,
        count(*) FILTER (WHERE created_at >= :t0 AND created_at < :t1) AS created,
        count(*) FILTER (WHERE status = 'completed' AND completed_at >= :t0 AND completed_at < :t1) AS completed,
        count(*) FILTER (WHERE status = 'cancelled' AND cancelled_at >= :t0 AND cancelled_at < :t1) AS cancelled,
        -- preventive
        count(*) FILTER (WHERE work_type = 'preventive' AND status IN :active AND due_at < :now)
            AS pm_open_overdue,
        count(*) FILTER (WHERE work_type = 'preventive' AND status <> 'cancelled'
                         AND due_at >= :t0 AND due_at < least(:t1, :now)) AS pm_due,
        count(*) FILTER (WHERE work_type = 'preventive' AND status = 'completed'
                         AND due_at >= :t0 AND due_at < least(:t1, :now) AND completed_at <= due_at)
            AS pm_on_time,
        -- corrective
        count(*) FILTER (WHERE work_type = 'corrective' AND created_at >= :t0 AND created_at < :t1)
            AS failures,
        count(*) FILTER (WHERE work_type = 'corrective' AND status = 'completed'
                         AND completed_at >= :t0 AND completed_at < :t1) AS corrective_completed,
        avg(extract(epoch FROM completed_at - started_at) / 3600.0)
            FILTER (WHERE work_type = 'corrective' AND status = 'completed' AND started_at IS NOT NULL
                    AND completed_at >= :t0 AND completed_at < :t1) AS mttr_hours,
        avg(extract(epoch FROM started_at - created_at) / 3600.0)
            FILTER (WHERE work_type = 'corrective' AND started_at >= :t0 AND started_at < :t1)
            AS response_hours
    FROM work_orders
""")

_REQUESTS = text("""
    SELECT count(*) FILTER (WHERE status IN ('submitted', 'under_review')) AS awaiting_review,
           count(*) FILTER (WHERE status = 'approved') AS approved,
           count(*) FILTER (WHERE created_at >= :t0 AND created_at < :t1) AS created
    FROM maintenance_requests
""")

_PLANS = text("""
    SELECT count(*) FILTER (WHERE next_due_date < :today) AS overdue,
           count(*) FILTER (WHERE next_due_date >= :today AND next_due_date <= :today + 7) AS due_soon
    FROM maintenance_plans WHERE is_active
""")

_COSTS = text("""
    SELECT count(*) AS interventions,
           coalesce(sum(i.labor_minutes), 0) AS labor_minutes,
           coalesce(sum(i.labor_cost), 0) AS labor_cost,
           coalesce(sum(i.other_cost), 0) AS other_cost,
           coalesce(sum(p.parts_cost), 0) AS parts_cost
    FROM interventions i
    LEFT JOIN (SELECT intervention_id, sum(quantity_used * unit_cost_snapshot) AS parts_cost
               FROM intervention_parts GROUP BY intervention_id) p ON p.intervention_id = i.id
    WHERE i.started_at >= :t0 AND i.started_at < :t1
""")

# Seconds of each event inside [t0, min(t1, now)).
_OVERLAP = ("greatest(0, extract(epoch FROM least(coalesce(d.ended_at, :now), :t1, :now) "
            "- greatest(d.started_at, :t0)))")

_DOWNTIME = text(f"""
    SELECT coalesce(sum({_OVERLAP}), 0) / 3600.0 AS hours,
           coalesce(sum({_OVERLAP}) FILTER (WHERE NOT d.is_planned), 0) / 3600.0 AS unplanned_hours,
           (SELECT count(*) FROM equipment WHERE archived_at IS NULL) AS active_equipment
    FROM equipment_downtime_events d
    WHERE d.started_at < least(:t1, :now) AND (d.ended_at IS NULL OR d.ended_at > :t0)
""")

_INVENTORY = text("""
    SELECT count(*) AS active_parts,
           count(*) FILTER (WHERE quantity_on_hand <= minimum_stock) AS low_stock,
           coalesce(sum(greatest(quantity_on_hand, 0) * unit_cost), 0) AS stock_value
    FROM spare_parts WHERE archived_at IS NULL
""")

_TOP_EQUIPMENT = text(f"""
    WITH f AS (
        SELECT equipment_id, count(*) AS failures FROM work_orders
        WHERE work_type = 'corrective' AND created_at >= :t0 AND created_at < :t1
        GROUP BY equipment_id
    ), dt AS (
        SELECT d.equipment_id, sum({_OVERLAP}) / 3600.0 AS hours
        FROM equipment_downtime_events d
        WHERE d.started_at < least(:t1, :now) AND (d.ended_at IS NULL OR d.ended_at > :t0)
        GROUP BY d.equipment_id
    )
    SELECT e.id, e.asset_code, e.name, f.failures, coalesce(dt.hours, 0) AS downtime_hours
    FROM f JOIN equipment e ON e.id = f.equipment_id
    LEFT JOIN dt ON dt.equipment_id = f.equipment_id
    ORDER BY f.failures DESC, downtime_hours DESC, e.asset_code
    LIMIT 5
""")

_TECHNICIANS = text("""
    WITH a AS (
        SELECT wa.membership_id,
               count(*) FILTER (WHERE w.status IN :active) AS open_assigned,
               count(*) FILTER (WHERE w.status = 'completed' AND w.completed_at >= :t0
                                AND w.completed_at < :t1) AS completed
        FROM work_order_assignments wa JOIN work_orders w ON w.id = wa.work_order_id
        GROUP BY wa.membership_id
    ), l AS (
        SELECT performed_by_membership_id AS membership_id, coalesce(sum(labor_minutes), 0) AS labor_minutes
        FROM interventions WHERE started_at >= :t0 AND started_at < :t1
        GROUP BY performed_by_membership_id
    )
    SELECT coalesce(a.membership_id, l.membership_id) AS membership_id,
           coalesce(a.open_assigned, 0) AS open_assigned, coalesce(a.completed, 0) AS completed,
           coalesce(l.labor_minutes, 0) AS labor_minutes
    FROM a FULL JOIN l ON l.membership_id = a.membership_id
    WHERE coalesce(a.open_assigned, 0) + coalesce(a.completed, 0) + coalesce(l.labor_minutes, 0) > 0
    ORDER BY open_assigned DESC, completed DESC, labor_minutes DESC, membership_id
    LIMIT 50
""")


def _one(db: Session, query, params: dict[str, Any]) -> dict[str, Any]:
    return dict(db.execute(query, params).mappings().one())


def dashboard(db: Session, b: dict[str, Any]) -> dict[str, Any]:
    p = {"t0": b["t0"], "t1": b["t1"], "now": b["now"], "today": b["today"], "active": ACTIVE}
    expanding = bindparam("active", expanding=True)
    return {
        "work_orders": _one(db, _WORK_ORDERS.bindparams(expanding), p),
        "requests": _one(db, _REQUESTS, p),
        "plans": _one(db, _PLANS, p),
        "costs": _one(db, _COSTS, p),
        "downtime": _one(db, _DOWNTIME, p),
        "inventory": _one(db, _INVENTORY, p),
        "top_equipment": [dict(r) for r in db.execute(_TOP_EQUIPMENT, p).mappings()],
        "technicians": [dict(r) for r in db.execute(_TECHNICIANS.bindparams(expanding), p).mappings()],
    }


# ------------------------------------------------------------------------ CSV exports
# Times are rendered in the company time zone (:tz). Each query is capped by :limit.

_TS = "to_char({col} AT TIME ZONE :tz, 'YYYY-MM-DD HH24:MI')"

EXPORTS: dict[str, tuple[list[str], str]] = {
    "work-orders": (
        ["reference", "title", "asset_code", "equipment", "work_type", "priority", "status", "request",
         "created_at", "due_at", "started_at", "completed_at", "cancelled_at", "assignees", "interventions",
         "labor_minutes", "labor_cost", "other_cost", "parts_cost", "total_cost"],
        f"""
        WITH iv AS (
            SELECT i.work_order_id, count(*) AS n, coalesce(sum(i.labor_minutes), 0) AS labor_minutes,
                   sum(i.labor_cost) AS labor_cost, sum(i.other_cost) AS other_cost,
                   coalesce(sum(p.parts_cost), 0) AS parts_cost
            FROM interventions i
            LEFT JOIN (SELECT intervention_id, sum(quantity_used * unit_cost_snapshot) AS parts_cost
                       FROM intervention_parts GROUP BY intervention_id) p ON p.intervention_id = i.id
            GROUP BY i.work_order_id
        ), asg AS (
            SELECT wa.work_order_id, string_agg(u.full_name, '; ' ORDER BY u.full_name) AS names
            FROM work_order_assignments wa
            JOIN company_memberships m ON m.id = wa.membership_id JOIN users u ON u.id = m.user_id
            GROUP BY wa.work_order_id
        )
        SELECT w.reference, w.title, e.asset_code, e.name, w.work_type, w.priority, w.status, r.reference,
               {_TS.format(col="w.created_at")}, {_TS.format(col="w.due_at")}, {_TS.format(col="w.started_at")},
               {_TS.format(col="w.completed_at")}, {_TS.format(col="w.cancelled_at")}, asg.names,
               coalesce(iv.n, 0), coalesce(iv.labor_minutes, 0), coalesce(iv.labor_cost, 0),
               coalesce(iv.other_cost, 0), coalesce(iv.parts_cost, 0),
               coalesce(iv.labor_cost, 0) + coalesce(iv.other_cost, 0) + coalesce(iv.parts_cost, 0)
        FROM work_orders w JOIN equipment e ON e.id = w.equipment_id
        LEFT JOIN maintenance_requests r ON r.id = w.request_id
        LEFT JOIN iv ON iv.work_order_id = w.id LEFT JOIN asg ON asg.work_order_id = w.id
        WHERE w.created_at >= :t0 AND w.created_at < :t1
        ORDER BY w.created_at, w.id LIMIT :limit
        """,
    ),
    "interventions": (
        ["work_order", "asset_code", "equipment", "work_type", "technician", "started_at", "completed_at",
         "labor_minutes", "labor_cost", "other_cost", "parts_cost", "total_cost", "work_performed",
         "failure_symptoms", "root_cause"],
        f"""
        SELECT w.reference, e.asset_code, e.name, w.work_type, u.full_name,
               {_TS.format(col="i.started_at")}, {_TS.format(col="i.completed_at")}, i.labor_minutes,
               i.labor_cost, i.other_cost, coalesce(p.parts_cost, 0),
               i.labor_cost + i.other_cost + coalesce(p.parts_cost, 0),
               i.work_performed, i.failure_symptoms, i.root_cause
        FROM interventions i JOIN work_orders w ON w.id = i.work_order_id
        JOIN equipment e ON e.id = w.equipment_id
        LEFT JOIN company_memberships m ON m.id = i.performed_by_membership_id
        LEFT JOIN users u ON u.id = m.user_id
        LEFT JOIN (SELECT intervention_id, sum(quantity_used * unit_cost_snapshot) AS parts_cost
                   FROM intervention_parts GROUP BY intervention_id) p ON p.intervention_id = i.id
        WHERE i.started_at >= :t0 AND i.started_at < :t1
        ORDER BY i.started_at, i.id LIMIT :limit
        """,
    ),
    "spare-parts": (
        ["part_number", "name", "storage_location", "quantity_on_hand", "minimum_stock", "low_stock",
         "unit_cost", "stock_value", "archived"],
        """
        SELECT part_number, name, storage_location, quantity_on_hand, minimum_stock,
               CASE WHEN archived_at IS NULL AND quantity_on_hand <= minimum_stock THEN 'yes' ELSE 'no' END,
               unit_cost, greatest(quantity_on_hand, 0) * unit_cost,
               CASE WHEN archived_at IS NULL THEN 'no' ELSE 'yes' END
        FROM spare_parts WHERE (archived_at IS NULL OR :include_archived)
        ORDER BY lower(part_number), id LIMIT :limit
        """,
    ),
    "inventory-transactions": (
        ["created_at", "part_number", "part", "transaction_type", "quantity_change", "balance_after",
         "unit_cost", "work_order", "note", "created_by"],
        f"""
        SELECT {_TS.format(col="t.created_at")}, s.part_number, s.name, t.transaction_type, t.quantity_change,
               t.balance_after, t.unit_cost, w.reference, t.note, u.full_name
        FROM inventory_transactions t JOIN spare_parts s ON s.id = t.spare_part_id
        LEFT JOIN work_orders w ON w.id = t.work_order_id
        LEFT JOIN company_memberships m ON m.id = t.created_by_membership_id
        LEFT JOIN users u ON u.id = m.user_id
        WHERE t.created_at >= :t0 AND t.created_at < :t1
        ORDER BY t.created_at, t.id LIMIT :limit
        """,
    ),
}


def export_rows(db: Session, kind: str, params: dict[str, Any]) -> list[tuple]:
    return [tuple(r) for r in db.execute(text(EXPORTS[kind][1]), params)]
