/** Mirrors of the backend response schemas used by the frontend. */

export type Language = "fr" | "en" | "ar";

export interface User {
  id: string;
  email: string;
  full_name: string;
  preferred_language: Language | null;
  is_active: boolean;
  created_at: string;
}

export interface LoginResponse {
  access_token: string;
  expires_at: string;
  csrf_token: string;
  user: User;
}

export interface Company {
  id: string;
  name: string;
  slug: string;
  country: string;
  timezone: string;
  default_language: Language;
  status: "active" | "suspended";
  created_at: string;
}

export interface Membership {
  membership_id: string;
  status: "active" | "disabled";
  joined_at: string;
  company: Company;
}

export interface CompanyContext {
  company: Company;
  membership_id: string;
  role: { id: string; name: string; is_system: boolean };
  permissions: string[];
}

export interface PersonRef {
  membership_id: string;
  full_name: string | null;
}

export type Money = string;

export interface Dashboard {
  generated_at: string;
  period: { from: string; to: string; timezone: string; starts_at: string; ends_at: string };
  work_orders: {
    open_by_status: Record<"pending" | "assigned" | "in_progress" | "on_hold", number>;
    open_total: number;
    overdue: number;
    created: number;
    completed: number;
    cancelled: number;
  };
  requests: { awaiting_review: number; approved_not_converted: number; created: number };
  preventive: {
    plans_overdue: number;
    plans_due_next_7_days: number;
    open_overdue: number;
    due: number;
    completed_on_time: number;
    compliance_percent: number | null;
  };
  reliability: {
    corrective_created: number;
    corrective_completed: number;
    mttr_hours: number | null;
    mean_response_hours: number | null;
    downtime_hours: number;
    unplanned_downtime_hours: number;
    availability_percent: number | null;
    mtbf_hours: number | null;
    active_equipment: number;
  };
  costs: {
    interventions: number;
    labor_minutes: number;
    labor_cost: Money;
    other_cost: Money;
    parts_cost: Money;
    total_cost: Money;
  };
  inventory: { active_parts: number; low_stock: number; stock_value: Money };
  top_equipment: { id: string; asset_code: string; name: string; corrective_work_orders: number; downtime_hours: number }[];
  technicians: { technician: PersonRef; open_assigned: number; completed: number; labor_minutes: number }[];
}

// ------------------------------------------------------------------------ equipment

export type Criticality = "low" | "medium" | "high" | "critical";
export type EquipmentStatus = "operational" | "maintenance" | "out_of_service";
export type DocumentType = "manual" | "datasheet" | "certificate" | "drawing" | "photo" | "other";

export const CRITICALITIES: Criticality[] = ["low", "medium", "high", "critical"];
export const EQUIPMENT_STATUSES: EquipmentStatus[] = ["operational", "maintenance", "out_of_service"];
export const DOCUMENT_TYPES: DocumentType[] = ["manual", "datasheet", "certificate", "drawing", "photo", "other"];

export interface Page<T> {
  items: T[];
  total: number;
  limit: number;
  offset: number;
}

export interface GroupSummary {
  id: string;
  name: string;
  archived: boolean;
}

export interface Group {
  id: string;
  name: string;
  description: string | null;
  archived_at: string | null;
  created_at: string;
  updated_at: string;
  equipment_count?: number;
}

export interface Equipment {
  id: string;
  asset_code: string;
  name: string;
  department: GroupSummary | null;
  category: GroupSummary | null;
  manufacturer: string | null;
  model: string | null;
  serial_number: string | null;
  location: string | null;
  description: string | null;
  criticality: Criticality;
  status: EquipmentStatus;
  installation_date: string | null;
  qr_token: string;
  archived_at: string | null;
  document_count: number;
  created_at: string;
  updated_at: string;
}

/** Writable fields (POST body; PATCH sends only the changed ones). */
export interface EquipmentInput {
  asset_code: string;
  name: string;
  department_id: string | null;
  category_id: string | null;
  manufacturer: string | null;
  model: string | null;
  serial_number: string | null;
  location: string | null;
  description: string | null;
  criticality: Criticality;
  status: EquipmentStatus;
  installation_date: string | null;
}

export interface EquipmentDocument {
  id: string;
  equipment_id: string;
  file_name: string;
  content_type: string | null;
  size_bytes: number | null;
  document_type: DocumentType;
  uploaded_by_membership_id: string | null;
  created_at: string;
  updated_at: string;
}

export interface HistoryEntry {
  work_order_id: string;
  reference: string;
  title: string;
  work_type: "preventive" | "corrective";
  status: string;
  request_reference: string | null;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
  completion_summary: string | null;
  interventions: number;
  labor_minutes: number;
  labor_cost: Money;
  other_cost: Money;
  parts_cost: Money;
  technicians: PersonRef[];
}

export interface EquipmentHistory {
  totals: {
    work_orders: number;
    completed: number;
    corrective: number;
    preventive: number;
    interventions: number;
    labor_minutes: number;
    labor_cost: Money;
    other_cost: Money;
    parts_cost: Money;
  };
  items: HistoryEntry[];
  total: number;
  limit: number;
  offset: number;
}

// ------------------------------------------------------------------------ inventory

export interface SparePart {
  id: string;
  part_number: string;
  name: string;
  description: string | null;
  quantity_on_hand: number;
  minimum_stock: number;
  /** Active part at or below its minimum stock (computed by the API). */
  is_low_stock: boolean;
  unit_cost: Money;
  stock_value: Money;
  storage_location: string | null;
  allow_negative_stock: boolean;
  archived_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface SparePartInput {
  part_number: string;
  name: string;
  description: string | null;
  minimum_stock: number;
  unit_cost: string;
  storage_location: string | null;
  allow_negative_stock: boolean;
  /** Creation only: the opening balance (an opening_balance ledger entry). */
  opening_quantity?: number;
}

export const TRANSACTION_TYPES = ["opening_balance", "receipt", "consumption", "return", "adjustment"] as const;
export type TransactionType = (typeof TRANSACTION_TYPES)[number];
/** Types that can be recorded by hand; consumption comes from interventions only. */
export type ManualTransactionType = Exclude<TransactionType, "consumption">;

export interface StockTransaction {
  id: string;
  spare_part_id: string;
  transaction_type: TransactionType;
  quantity_change: number;
  balance_after: number;
  unit_cost: Money | null;
  work_order_id: string | null;
  intervention_part_id: string | null;
  note: string | null;
  created_by: PersonRef | null;
  created_at: string;
}

export interface TransactionInput {
  transaction_type: ManualTransactionType;
  quantity: number;
  unit_cost?: string | null;
  update_unit_cost?: boolean;
  work_order_id?: string | null;
  note?: string | null;
}

/** The fields of a work order the stock screens need (returns from a work order). */
export interface WorkOrderSummary {
  id: string;
  reference: string;
  title: string;
  status: string;
}

// ------------------------------------------------------------------------ maintenance (Phase 2.4 API)

export const PRIORITIES = ["low", "medium", "high", "critical"] as const;
export type Priority = (typeof PRIORITIES)[number];

export const REQUEST_STATUSES = ["submitted", "under_review", "approved", "rejected", "converted"] as const;
export type RequestStatus = (typeof REQUEST_STATUSES)[number];

export const WORK_ORDER_STATUSES = ["pending", "assigned", "in_progress", "on_hold", "completed", "cancelled"] as const;
export type WorkOrderStatus = (typeof WORK_ORDER_STATUSES)[number];
export type WorkOrderTarget = "in_progress" | "on_hold" | "completed" | "cancelled";

export const WORK_TYPES = ["corrective", "preventive"] as const;
export type WorkType = (typeof WORK_TYPES)[number];

export const PLAN_FREQUENCIES = ["daily", "weekly", "monthly", "quarterly", "annually", "custom_days"] as const;
export type PlanFrequency = (typeof PLAN_FREQUENCIES)[number];

export interface EquipmentRef {
  id: string;
  asset_code: string;
  name: string;
  archived: boolean;
}

export interface StatusChange {
  from_status: string | null;
  to_status: string;
  changed_by: PersonRef | null;
  note: string | null;
  changed_at: string;
}

export interface MaintenanceRequest {
  id: string;
  reference: string;
  equipment: EquipmentRef;
  title: string;
  description: string;
  priority: Priority;
  status: RequestStatus;
  requested_by: PersonRef;
  reviewed_by: PersonRef | null;
  reviewed_at: string | null;
  rejection_reason: string | null;
  work_order_ids: string[];
  attachment_count: number;
  created_at: string;
  updated_at: string;
}

export interface MaintenanceRequestDetail extends MaintenanceRequest {
  status_history: StatusChange[];
}

export interface RequestInput {
  equipment_id: string;
  title: string;
  description: string;
  priority: Priority;
}

export interface ConvertInput {
  title?: string;
  description?: string | null;
  priority?: Priority;
  due_at?: string | null;
  assignee_membership_ids?: string[];
  tasks?: string[];
  note?: string | null;
}

export interface RequestAttachment {
  id: string;
  request_id: string;
  attachment_type: "photo" | "document";
  file_name: string;
  content_type: string | null;
  size_bytes: number | null;
  uploaded_by: PersonRef | null;
  created_at: string;
}

export interface Assignment {
  membership_id: string;
  full_name: string | null;
  assigned_by: PersonRef | null;
  assigned_at: string;
}

export interface WorkOrderTask {
  id: string;
  sequence_number: number;
  description: string;
  is_completed: boolean;
  completed_at: string | null;
  completed_by: PersonRef | null;
  notes: string | null;
  from_plan: boolean;
}

export interface WorkOrder {
  id: string;
  reference: string;
  equipment: EquipmentRef;
  request_id: string | null;
  plan_id: string | null;
  plan_due_date: string | null;
  title: string;
  description: string | null;
  work_type: WorkType;
  priority: Priority;
  status: WorkOrderStatus;
  due_at: string | null;
  is_overdue: boolean;
  started_at: string | null;
  completed_at: string | null;
  cancelled_at: string | null;
  completion_summary: string | null;
  created_by: PersonRef | null;
  assignees: Assignment[];
  task_count: number;
  tasks_completed: number;
  created_at: string;
  updated_at: string;
}

export interface WorkOrderDetail extends WorkOrder {
  tasks: WorkOrderTask[];
  status_history: StatusChange[];
}

export interface WorkOrderInput {
  equipment_id?: string;
  request_id?: string;
  title: string;
  description?: string | null;
  work_type?: WorkType;
  priority?: Priority;
  due_at?: string | null;
  assignee_membership_ids?: string[];
  tasks?: { description: string }[];
}

export interface WorkOrderComment {
  id: string;
  author: PersonRef;
  body: string;
  created_at: string;
  updated_at: string;
}

export interface Intervention {
  id: string;
  work_order_id: string;
  performed_by: PersonRef;
  work_performed: string;
  failure_symptoms: string | null;
  root_cause: string | null;
  started_at: string;
  completed_at: string | null;
  labor_minutes: number | null;
  labor_cost: string;
  other_cost: string;
  parts_cost: string;
  created_at: string;
  updated_at: string;
}

export interface InterventionInput {
  work_performed: string;
  failure_symptoms?: string | null;
  root_cause?: string | null;
  started_at: string;
  completed_at?: string | null;
  labor_minutes?: number | null;
  labor_cost?: string;
  other_cost?: string;
  /** Another technician: `work_order.manage` only (creation only). */
  performed_by_membership_id?: string;
}

export interface PartUse {
  id: string;
  intervention_id: string;
  spare_part_id: string;
  part_number: string;
  name: string;
  quantity_used: number;
  unit_cost_snapshot: string;
  total_cost: string;
  created_at: string;
}

export interface PlanTask {
  id: string;
  sequence_number: number;
  description: string;
}

export interface MaintenancePlan {
  id: string;
  equipment: EquipmentRef;
  name: string;
  description: string | null;
  frequency: PlanFrequency;
  interval_value: number;
  start_date: string;
  next_due_date: string;
  assigned_to: PersonRef | null;
  is_active: boolean;
  tasks: PlanTask[];
  work_order_count: number;
  created_at: string;
  updated_at: string;
}

export interface PlanInput {
  equipment_id: string;
  name: string;
  description: string | null;
  frequency: PlanFrequency;
  interval_value: number;
  start_date: string;
  next_due_date?: string | null;
  assigned_membership_id: string | null;
  tasks?: { description: string }[];
}

export interface GenerateResult {
  generated: { plan_id: string; due_date: string; work_order_id: string; reference: string; created: boolean }[];
  skipped_overdue: number;
  next_due_dates: Record<string, string>;
}

export interface Member {
  membership_id: string;
  user_id: string;
  email: string;
  full_name: string;
  status: "active" | "disabled";
  joined_at: string;
  disabled_at: string | null;
  role: { id: string; name: string; is_system: boolean; template_key: string | null };
}

export interface Role {
  id: string;
  name: string;
  is_system: boolean;
  template_key: string | null;
  description: string | null;
  permissions: string[];
  member_count: number;
}
