"""Dashboard KPIs and CSV exports."""

from __future__ import annotations

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response

from app.api.deps import ClientInet, TenantDb, require_permission
from app.core.errors import error_responses
from app.db.tenant import TenantContext
from app.schemas.reporting import Dashboard
from app.services import reporting_service

router = APIRouter(prefix="/companies/{company_id}", tags=["reporting"])

CanAnalyse = Annotated[TenantContext, Depends(require_permission("analytics.view"))]
CanExportWork = Annotated[TenantContext, Depends(require_permission("report.export", "work_order.view"))]
CanExportStock = Annotated[TenantContext, Depends(require_permission("report.export", "spare_part.view"))]

DateFrom = Annotated[date | None, Query(alias="from", description="First day (company time zone). "
                                                                  "Default: 29 days before `to`.")]
DateTo = Annotated[date | None, Query(alias="to", description="Last day, inclusive. Default: today.")]
_PERIOD = " Period: `from`..`to` in the company time zone, at most 366 days."
_CSV = {200: {"content": {"text/csv": {}}, "description": "UTF-8 CSV (with BOM), downloaded as a file."}}


@router.get("/dashboard", response_model=Dashboard, response_model_by_alias=True, summary="Dashboard KPIs",
            description="Work order, request, preventive compliance, reliability (MTTR, MTBF, availability), "
                        "cost, inventory and workload figures. Snapshot figures are as of now; flows cover "
                        "the period." + _PERIOD + " Requires `analytics.view`.",
            responses=error_responses(401, 403, 422))
def dashboard(db: TenantDb, ctx: CanAnalyse, date_from: DateFrom = None, date_to: DateTo = None) -> Dashboard:
    return reporting_service.dashboard(db, date_from, date_to)


def _csv(name: str, body: bytes) -> Response:
    return Response(body, media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}"',
                             "Cache-Control": "no-store"})


def _export_doc(description: str) -> dict:
    return {"description": description + _PERIOD + " At most 50,000 rows. Audited.",
            "response_class": Response, "responses": {**_CSV, **error_responses(401, 403, 422)}}


@router.get("/reports/work-orders.csv", summary="Export work orders (CSV)", **_export_doc(
    "Work orders created in the period, with assignees and costs. Requires `report.export` and `work_order.view`."))
def export_work_orders(db: TenantDb, ctx: CanExportWork, ip: ClientInet, date_from: DateFrom = None,
                       date_to: DateTo = None) -> Response:
    return _csv(*reporting_service.export(db, "work-orders", date_from, date_to, ip=ip))


@router.get("/reports/interventions.csv", summary="Export interventions and costs (CSV)", **_export_doc(
    "Interventions started in the period. Requires `report.export` and `work_order.view`."))
def export_interventions(db: TenantDb, ctx: CanExportWork, ip: ClientInet, date_from: DateFrom = None,
                         date_to: DateTo = None) -> Response:
    return _csv(*reporting_service.export(db, "interventions", date_from, date_to, ip=ip))


@router.get("/reports/inventory-transactions.csv", summary="Export the stock ledger (CSV)", **_export_doc(
    "Stock movements in the period. Requires `report.export` and `spare_part.view`."))
def export_inventory_transactions(db: TenantDb, ctx: CanExportStock, ip: ClientInet, date_from: DateFrom = None,
                                  date_to: DateTo = None) -> Response:
    return _csv(*reporting_service.export(db, "inventory-transactions", date_from, date_to, ip=ip))


@router.get("/reports/spare-parts.csv", summary="Export spare parts stock (CSV)",
            description="Current stock and value. Requires `report.export` and `spare_part.view`. Audited.",
            response_class=Response, responses={**_CSV, **error_responses(401, 403, 422)})
def export_spare_parts(db: TenantDb, ctx: CanExportStock, ip: ClientInet,
                       include_archived: Annotated[bool, Query()] = False) -> Response:
    return _csv(*reporting_service.export(db, "spare-parts", None, None, include_archived=include_archived, ip=ip))
