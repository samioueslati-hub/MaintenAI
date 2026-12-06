/**
 * Which actions to offer, mirroring the API's rules (backend services request_service,
 * work_order_service, intervention_service). These are display hints only: the API and the
 * database policies re-check every action and answer 403/409 otherwise.
 */
import type { MaintenanceRequest, WorkOrder, WorkOrderTarget } from "../api/types";
import type { CompanyState } from "../company/CompanyContext";

const OPEN_REQUEST = new Set(["submitted", "under_review", "approved"]);

export function requestRights(request: MaintenanceRequest, { can, membership_id }: Pick<CompanyState, "can" | "membership_id">) {
  const open = OPEN_REQUEST.has(request.status);
  const reviewer = can("maintenance_request.review");
  const requester = request.requested_by.membership_id === membership_id;
  return {
    open,
    reviewer,
    edit: open && (reviewer || (requester && request.status === "submitted")),
    startReview: reviewer && request.status === "submitted",
    approve: reviewer && (request.status === "submitted" || request.status === "under_review"),
    reject: reviewer && open,
    convert: open && reviewer && can("work_order.create"),
    /** Further work orders may reference an approved or converted request. */
    extraWorkOrder: can("work_order.create") && (request.status === "approved" || request.status === "converted"),
    attach: open && (reviewer || requester),
  };
}

const NEXT: Record<string, WorkOrderTarget[]> = {
  pending: ["in_progress", "on_hold", "cancelled"],
  assigned: ["in_progress", "on_hold", "cancelled"],
  in_progress: ["on_hold", "completed", "cancelled"],
  on_hold: ["in_progress", "cancelled"],
};

const WORKING = new Set(["in_progress", "on_hold"]);

export function workOrderRights(wo: WorkOrder, { can, membership_id }: Pick<CompanyState, "can" | "membership_id">) {
  const open = wo.status in NEXT;
  const manager = can("work_order.manage");
  const assigned = wo.assignees.some((a) => a.membership_id === membership_id);
  const worker = manager || (can("work_order.execute") && assigned);
  const working = WORKING.has(wo.status);
  return {
    open,
    manager,
    assigned,
    worker,
    working,
    edit: open && manager,
    /** Executors may start, hold, resume and complete; only managers cancel. */
    transitions: open && worker ? (NEXT[wo.status] ?? []).filter((s) => manager || s !== "cancelled") : [],
    assign: open && can("work_order.assign"),
    manageTasks: open && manager,
    tickTasks: working && worker,
    comment: can("work_order.create") || worker,
    record: working && worker && can("intervention.record"),
  };
}
