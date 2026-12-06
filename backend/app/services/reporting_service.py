"""Dashboard KPIs and CSV exports.

Periods are calendar dates in the company time zone: ``from`` 00:00 to the day after ``to``
00:00. Defaults: the 30 days ending today. At most 366 days. Everything is read under the
tenant's RLS, so figures only ever cover the current company."""

from __future__ import annotations

import csv
import io
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.repositories import audit, people
from app.repositories import reporting as repo
from app.schemas.reporting import (
    CostKpis,
    Dashboard,
    EquipmentKpi,
    InventoryKpis,
    Period,
    PreventiveKpis,
    ReliabilityKpis,
    RequestKpis,
    TechnicianKpi,
    WorkOrderKpis,
)
from app.services.maintenance_common import person

MAX_DAYS = 366
EXPORT_MAX_ROWS = 50_000
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


class InvalidPeriod(AppError):
    status, code = 422, "invalid_period"


class ExportTooLarge(AppError):
    status, code = 422, "export_too_large"
    detail = f"The export exceeds {EXPORT_MAX_ROWS} rows; choose a shorter period."


def _bounds(db: Session, date_from: date | None, date_to: date | None) -> dict[str, Any]:
    b = repo.bounds(db, date_from, date_to)
    if b["d_from"] > b["d_to"]:
        raise InvalidPeriod("'from' must not be after 'to'.")
    if (b["d_to"] - b["d_from"]).days + 1 > MAX_DAYS:
        raise InvalidPeriod(f"The period cannot exceed {MAX_DAYS} days.")
    return b


def _round(value, digits: int = 2) -> float | None:
    return None if value is None else round(float(value), digits)


def _percent(part: int, whole: int) -> float | None:
    return round(100.0 * part / whole, 1) if whole else None


def dashboard(db: Session, date_from: date | None, date_to: date | None) -> Dashboard:
    b = _bounds(db, date_from, date_to)
    data = repo.dashboard(db, b)
    wo, dt = data["work_orders"], data["downtime"]

    elapsed_hours = max(0.0, (min(b["t1"], b["now"]) - b["t0"]).total_seconds() / 3600)
    equipment_hours = elapsed_hours * dt["active_equipment"]
    downtime = float(dt["hours"])
    unplanned = float(dt["unplanned_hours"])
    availability = (round(100.0 * max(0.0, 1 - downtime / equipment_hours), 2) if equipment_hours else None)
    mtbf = (round((equipment_hours - unplanned) / wo["failures"], 1)
            if wo["failures"] and equipment_hours else None)

    costs = data["costs"]
    names = people.names(db, (t["membership_id"] for t in data["technicians"]))
    open_by_status = {s: wo[s] for s in repo.ACTIVE}
    return Dashboard(
        generated_at=b["now"],
        period=Period(date_from=b["d_from"], date_to=b["d_to"], timezone=b["tz"], starts_at=b["t0"],
                      ends_at=b["t1"]),
        work_orders=WorkOrderKpis(open_by_status=open_by_status, open_total=sum(open_by_status.values()),
                                  overdue=wo["overdue"], created=wo["created"], completed=wo["completed"],
                                  cancelled=wo["cancelled"]),
        requests=RequestKpis(awaiting_review=data["requests"]["awaiting_review"],
                             approved_not_converted=data["requests"]["approved"],
                             created=data["requests"]["created"]),
        preventive=PreventiveKpis(plans_overdue=data["plans"]["overdue"],
                                  plans_due_next_7_days=data["plans"]["due_soon"],
                                  open_overdue=wo["pm_open_overdue"], due=wo["pm_due"],
                                  completed_on_time=wo["pm_on_time"],
                                  compliance_percent=_percent(wo["pm_on_time"], wo["pm_due"])),
        reliability=ReliabilityKpis(corrective_created=wo["failures"],
                                    corrective_completed=wo["corrective_completed"],
                                    mttr_hours=_round(wo["mttr_hours"]),
                                    mean_response_hours=_round(wo["response_hours"]),
                                    downtime_hours=round(downtime, 2), unplanned_downtime_hours=round(unplanned, 2),
                                    availability_percent=availability, mtbf_hours=mtbf,
                                    active_equipment=dt["active_equipment"]),
        costs=CostKpis(interventions=costs["interventions"], labor_minutes=costs["labor_minutes"],
                       labor_cost=costs["labor_cost"], other_cost=costs["other_cost"],
                       parts_cost=costs["parts_cost"],
                       total_cost=costs["labor_cost"] + costs["other_cost"] + costs["parts_cost"]),
        inventory=InventoryKpis(**data["inventory"]),
        top_equipment=[EquipmentKpi(id=e["id"], asset_code=e["asset_code"], name=e["name"],
                                    corrective_work_orders=e["failures"],
                                    downtime_hours=round(float(e["downtime_hours"]), 2))
                       for e in data["top_equipment"]],
        technicians=[TechnicianKpi(technician=person(names, t["membership_id"]), open_assigned=t["open_assigned"],
                                   completed=t["completed"], labor_minutes=t["labor_minutes"])
                     for t in data["technicians"]],
    )


def _cell(value: Any) -> str:
    """Neutralises spreadsheet formulas (CSV injection): text starting with = + - @ TAB CR
    gets a leading apostrophe. Numbers are written as-is (negative quantities stay numeric)."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, int | float | Decimal):
        return str(value)
    text = str(value)
    return "'" + text if text.startswith(_FORMULA_PREFIXES) else text


def export(db: Session, kind: str, date_from: date | None, date_to: date | None, *,
           include_archived: bool = False, ip: str | None) -> tuple[str, bytes]:
    """(file name, UTF-8 CSV with BOM so spreadsheet software detects the encoding)."""
    b = _bounds(db, date_from, date_to)
    header, _ = repo.EXPORTS[kind]
    rows = repo.export_rows(db, kind, {"t0": b["t0"], "t1": b["t1"], "tz": b["tz"],
                                       "include_archived": include_archived, "limit": EXPORT_MAX_ROWS + 1})
    if len(rows) > EXPORT_MAX_ROWS:
        raise ExportTooLarge()
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(header)
    writer.writerows([_cell(v) for v in row] for row in rows)
    dated = kind != "spare-parts"
    name = f"{kind}_{b['d_from']}_{b['d_to']}.csv" if dated else f"{kind}_{b['today']}.csv"
    audit.record(db, action="report.exported", entity_type="report", entity_id=None,
                 changes={"report": kind, "rows": len(rows),
                          **({"from": b["d_from"], "to": b["d_to"]} if dated else {})}, ip_address=ip)
    return name, ("﻿" + buffer.getvalue()).encode("utf-8")
