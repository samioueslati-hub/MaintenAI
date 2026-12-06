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
