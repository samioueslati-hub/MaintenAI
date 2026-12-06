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
