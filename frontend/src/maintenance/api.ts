/** Maintenance module: thin hooks over the requests, work orders and preventive plans API.
 * Every workflow rule (statuses, who may act, assignment, open/closed state, stock) is
 * enforced by the API and the database; the UI only mirrors it to offer the right actions. */
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, download } from "../api/client";
import type {
  ConvertInput,
  Equipment,
  GenerateResult,
  Intervention,
  InterventionInput,
  MaintenancePlan,
  MaintenanceRequest,
  MaintenanceRequestDetail,
  Member,
  Page,
  PartUse,
  PlanInput,
  RequestAttachment,
  RequestInput,
  Role,
  SparePart,
  WorkOrder,
  WorkOrderComment,
  WorkOrderDetail,
  WorkOrderInput,
  WorkOrderTarget,
  WorkOrderTask,
} from "../api/types";
import { useCompany } from "../company/CompanyContext";

type Query = Record<string, string | number | boolean | undefined>;

const c = (companyId: string) => `/companies/${companyId}`;

/** Every maintenance view shares one key prefix per company: any write refreshes them all,
 * plus the equipment history and the dashboard, which are derived from work orders. */
function useInvalidate() {
  const queryClient = useQueryClient();
  const { company } = useCompany();
  /** `gone`: the API path of a record just deleted, not refetched (it would only answer 404). */
  return (gone?: string | null) => Promise.all([
    queryClient.invalidateQueries({
      queryKey: ["maintenance", company.id],
      predicate: (query) => !gone || query.queryKey[3] !== gone, // useOne keys: [.., company, kind, path]
    }),
    queryClient.invalidateQueries({ queryKey: ["work-orders", company.id] }),
    queryClient.invalidateQueries({ queryKey: ["equipment", company.id] }),
    queryClient.invalidateQueries({ queryKey: ["inventory", company.id] }),
    queryClient.invalidateQueries({ queryKey: ["dashboard", company.id] }),
  ]);
}

function useList<T>(kind: string, path: string, filters: Query, enabled = true) {
  const { company } = useCompany();
  return useQuery({
    queryKey: ["maintenance", company.id, kind, "list", filters],
    queryFn: ({ signal }) => api<Page<T>>(`${c(company.id)}${path}`, { query: filters, signal }),
    placeholderData: keepPreviousData,
    enabled,
  });
}

function useOne<T>(kind: string, path: string, enabled = true) {
  const { company } = useCompany();
  return useQuery({
    queryKey: ["maintenance", company.id, kind, path],
    queryFn: ({ signal }) => api<T>(`${c(company.id)}${path}`, { signal }),
    enabled,
  });
}

/**
 * A mutation on a company path; on success every maintenance view is refreshed, except the
 * record `deleted` names (its page navigates away instead of showing a 404).
 */
function useWrite<V, R = unknown>(request: (companyBase: string, variables: V) => Promise<R>,
  deleted?: (variables: V) => string | null) {
  const { company } = useCompany();
  const invalidate = useInvalidate();
  return useMutation({
    mutationFn: (variables: V) => request(c(company.id), variables),
    onSuccess: (_result, variables) => {
      return invalidate(deleted?.(variables));
    },
  });
}

// ------------------------------------------------------------------------ requests

export interface RequestFilters extends Query {
  search?: string;
  status?: string;
  priority?: string;
  equipment_id?: string;
  mine?: boolean;
  limit: number;
  offset: number;
}

export const useRequests = (filters: RequestFilters) => useList<MaintenanceRequest>("requests", "/maintenance-requests", filters);
export const useRequest = (id: string, enabled = true) =>
  useOne<MaintenanceRequestDetail>("requests", `/maintenance-requests/${id}`, enabled);
export const useAttachments = (id: string) =>
  useOne<RequestAttachment[]>("requests", `/maintenance-requests/${id}/attachments`);

export function useSaveRequest(id?: string) {
  return useWrite((base, body: Partial<RequestInput>) => id
    ? api<MaintenanceRequestDetail>(`${base}/maintenance-requests/${id}`, { method: "PATCH", body })
    : api<MaintenanceRequestDetail>(`${base}/maintenance-requests`, { method: "POST", body }));
}

export type ReviewAction = { action: "review" | "approve"; note?: string | null } | { action: "reject"; reason: string };

export function useReviewRequest(id: string) {
  return useWrite((base, input: ReviewAction) => {
    const body = input.action === "reject" ? { reason: input.reason } : { note: input.note || null };
    return api<MaintenanceRequestDetail>(`${base}/maintenance-requests/${id}/${input.action}`, { method: "POST", body });
  });
}

export function useConvertRequest(id: string) {
  return useWrite((base, body: ConvertInput) =>
    api<WorkOrderDetail>(`${base}/maintenance-requests/${id}/convert`, { method: "POST", body }));
}

export function useUploadAttachment(id: string) {
  return useWrite((base, file: File) => {
    const form = new FormData();
    form.append("file", file);
    return api<RequestAttachment>(`${base}/maintenance-requests/${id}/attachments`, { method: "POST", body: form });
  });
}

export function useDeleteAttachment(id: string) {
  return useWrite((base, attachmentId: string) =>
    api<void>(`${base}/maintenance-requests/${id}/attachments/${attachmentId}`, { method: "DELETE" }));
}

export const downloadAttachment = (companyId: string, requestId: string, attachmentId: string) =>
  download(`${c(companyId)}/maintenance-requests/${requestId}/attachments/${attachmentId}/content`);

// ------------------------------------------------------------------------ work orders

export interface WorkOrderFilters extends Query {
  search?: string;
  status?: string;
  priority?: string;
  work_type?: string;
  equipment_id?: string;
  request_id?: string;
  plan_id?: string;
  mine?: boolean;
  overdue?: boolean;
  limit: number;
  offset: number;
}

export const useWorkOrders = (filters: WorkOrderFilters, enabled = true) =>
  useList<WorkOrder>("work-orders", "/work-orders", filters, enabled);
export const useWorkOrder = (id: string) => useOne<WorkOrderDetail>("work-orders", `/work-orders/${id}`);
export const useComments = (id: string) => useOne<WorkOrderComment[]>("work-orders", `/work-orders/${id}/comments`);
export const useInterventions = (id: string) =>
  useOne<Intervention[]>("work-orders", `/work-orders/${id}/interventions`);
export const usePartsUsed = (workOrderId: string, interventionId: string) =>
  useOne<PartUse[]>("work-orders", `/work-orders/${workOrderId}/interventions/${interventionId}/parts`);

export function useSaveWorkOrder(id?: string) {
  return useWrite((base, body: Partial<WorkOrderInput>) => id
    ? api<WorkOrderDetail>(`${base}/work-orders/${id}`, { method: "PATCH", body })
    : api<WorkOrderDetail>(`${base}/work-orders`, { method: "POST", body }));
}

export interface TransitionInput {
  status: WorkOrderTarget;
  note?: string | null;
  completion_summary?: string | null;
}

export function useTransition(id: string) {
  return useWrite((base, body: TransitionInput) =>
    api<WorkOrderDetail>(`${base}/work-orders/${id}/status`, { method: "POST", body }));
}

export function useAssignment(id: string) {
  return useWrite((base, { membershipId, remove }: { membershipId: string; remove?: boolean }) => remove
    ? api<WorkOrderDetail>(`${base}/work-orders/${id}/assignments/${membershipId}`, { method: "DELETE" })
    : api<WorkOrderDetail>(`${base}/work-orders/${id}/assignments`, { method: "POST", body: { membership_id: membershipId } }));
}

export type TaskAction =
  | { kind: "add"; description: string }
  | { kind: "toggle"; taskId: string; is_completed: boolean }
  | { kind: "delete"; taskId: string };

export function useTaskAction(id: string) {
  return useWrite<TaskAction, WorkOrderTask | void>((base, input) => {
    const path = `${base}/work-orders/${id}/tasks`;
    if (input.kind === "add") return api<WorkOrderTask>(path, { method: "POST", body: { description: input.description } });
    if (input.kind === "toggle") {
      return api<WorkOrderTask>(`${path}/${input.taskId}`, { method: "PATCH", body: { is_completed: input.is_completed } });
    }
    return api<void>(`${path}/${input.taskId}`, { method: "DELETE" });
  });
}

export function useSaveComment(id: string) {
  return useWrite((base, { commentId, body }: { commentId?: string; body: string }) => commentId
    ? api<WorkOrderComment>(`${base}/work-orders/${id}/comments/${commentId}`, { method: "PATCH", body: { body } })
    : api<WorkOrderComment>(`${base}/work-orders/${id}/comments`, { method: "POST", body: { body } }));
}

export function useSaveIntervention(workOrderId: string, interventionId?: string) {
  return useWrite((base, body: Partial<InterventionInput>) => interventionId
    ? api<Intervention>(`${base}/work-orders/${workOrderId}/interventions/${interventionId}`, { method: "PATCH", body })
    : api<Intervention>(`${base}/work-orders/${workOrderId}/interventions`, { method: "POST", body }));
}

/** Consumes stock through the API (a `consumption` ledger entry written by the database). */
export function useUsePart(workOrderId: string, interventionId: string) {
  return useWrite((base, body: { spare_part_id: string; quantity: number }) =>
    api<PartUse>(`${base}/work-orders/${workOrderId}/interventions/${interventionId}/parts`, { method: "POST", body }));
}

// ------------------------------------------------------------------------ plans

export interface PlanFilters extends Query {
  search?: string;
  is_active?: boolean;
  equipment_id?: string;
  due_before?: string;
  limit: number;
  offset: number;
}

export const usePlans = (filters: PlanFilters) => useList<MaintenancePlan>("plans", "/maintenance-plans", filters);
export const usePlan = (id: string) => useOne<MaintenancePlan>("plans", `/maintenance-plans/${id}`);

export function useSavePlan(id?: string) {
  return useWrite((base, body: Partial<PlanInput>) => id
    ? api<MaintenancePlan>(`${base}/maintenance-plans/${id}`, { method: "PATCH", body })
    : api<MaintenancePlan>(`${base}/maintenance-plans`, { method: "POST", body }));
}

export function useReplacePlanTasks(id: string) {
  return useWrite((base, tasks: string[]) => api<MaintenancePlan>(`${base}/maintenance-plans/${id}/tasks`,
    { method: "PUT", body: { tasks: tasks.map((description) => ({ description })) } }));
}

export function usePlanAction(id: string) {
  type PlanAction = "activate" | "deactivate" | "delete" | "generate";
  return useWrite<PlanAction, MaintenancePlan | GenerateResult | void>((base, action) => {
    if (action === "delete") return api<void>(`${base}/maintenance-plans/${id}`, { method: "DELETE" });
    if (action === "generate") return api<GenerateResult>(`${base}/maintenance-plans/${id}/generate`, { method: "POST" });
    return api<MaintenancePlan>(`${base}/maintenance-plans/${id}/${action}`, { method: "POST" });
  }, (action) => action === "delete" ? `/maintenance-plans/${id}` : null);
}

/** Every active plan due today (company time zone); the API's optional `through` is not offered. */
export function useGenerateDue() {
  return useWrite<void, GenerateResult>((base) => api<GenerateResult>(`${base}/maintenance-plans/generate-due`,
    { method: "POST", body: {} }));
}

// ------------------------------------------------------------------------ pickers

/** Active equipment matching a code or name (requests, work orders and plans need active equipment). */
export function useEquipmentSearch(search: string) {
  const { company } = useCompany();
  return useQuery({
    queryKey: ["equipment", company.id, "pick", search],
    queryFn: ({ signal }) => api<Page<Equipment>>(`${c(company.id)}/equipment`,
      { query: { search: search || undefined, limit: 20 }, signal }),
    staleTime: 30_000,
    placeholderData: keepPreviousData,
  });
}

/** One equipment item, for a selection made outside the picker (e.g. `?equipment_id=` links). */
export function useEquipmentById(id: string, enabled: boolean) {
  const { company } = useCompany();
  return useQuery({
    queryKey: ["equipment", company.id, "pick-one", id],
    queryFn: ({ signal }) => api<Equipment>(`${c(company.id)}/equipment/${id}`, { signal }),
    enabled,
    staleTime: 30_000,
  });
}

/** Active, non-archived parts for consumption. */
export function usePartSearch(search: string, enabled: boolean) {
  const { company } = useCompany();
  return useQuery({
    queryKey: ["inventory", company.id, "pick", search],
    queryFn: ({ signal }) => api<Page<SparePart>>(`${c(company.id)}/spare-parts`,
      { query: { search: search || undefined, limit: 20 }, signal }),
    enabled,
    staleTime: 15_000,
    placeholderData: keepPreviousData,
  });
}

const EXECUTOR_PERMISSIONS = ["work_order.execute", "work_order.manage"];
const MEMBER_PAGE = 200; // the API's maximum page size
const MAX_MEMBER_PAGES = 50;

/**
 * Members who can be assigned (active, role holding work_order.execute or .manage). Needs
 * `user.view` to list members and roles; the API re-checks every assignee (`invalid_assignee`).
 */
export function useAssignableMembers(enabled: boolean) {
  const { company } = useCompany();
  return useQuery({
    queryKey: ["maintenance", company.id, "assignable"],
    queryFn: async ({ signal }) => {
      const listMembers = async () => {
        const all: Member[] = [];
        for (let page = 0; page < MAX_MEMBER_PAGES; page += 1) {
          const batch = await api<Page<Member>>(`${c(company.id)}/members`,
            { query: { status: "active", limit: MEMBER_PAGE, offset: page * MEMBER_PAGE }, signal });
          all.push(...batch.items);
          if (batch.items.length < MEMBER_PAGE || all.length >= batch.total) break;
        }
        return all;
      };
      const [members, roles] = await Promise.all([listMembers(), api<Role[]>(`${c(company.id)}/roles`, { signal })]);
      const executorRoles = new Set(roles.filter((r) => r.permissions.some((p) => EXECUTOR_PERMISSIONS.includes(p)))
        .map((r) => r.id));
      return members.filter((m) => executorRoles.has(m.role.id))
        .sort((a, b) => a.full_name.localeCompare(b.full_name, "fr"));
    },
    enabled,
    staleTime: 60_000,
  });
}
