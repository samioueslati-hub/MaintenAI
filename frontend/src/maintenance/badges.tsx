import { useTranslation } from "react-i18next";

import type { Priority, RequestStatus, WorkOrderStatus } from "../api/types";
import { CriticalityBadge } from "../equipment/badges";

/** Priorities share the four ordered levels of equipment criticality (bars + word). */
export function PriorityBadge({ priority }: { priority: Priority }) {
  const { t } = useTranslation();
  return (
    <span title={t("maintenance.priorityLabel", { value: t(`maintenance.priorities.${priority}`) })}>
      <CriticalityBadge criticality={priority} label={t(`maintenance.priorities.${priority}`)}
        srPrefix={t("maintenance.priority")} />
    </span>
  );
}

/** States pair an icon with the word, so meaning never depends on colour alone. */
const REQUEST_STYLE: Record<RequestStatus, { icon: string; className: string }> = {
  submitted: { icon: "○", className: "text-accent" },
  under_review: { icon: "◐", className: "text-warning-ink" },
  approved: { icon: "✓", className: "text-good" },
  rejected: { icon: "✕", className: "text-critical" },
  converted: { icon: "→", className: "text-ink-2" },
};

export function RequestStatusBadge({ status }: { status: RequestStatus }) {
  const { t } = useTranslation();
  const style = REQUEST_STYLE[status];
  return (
    <span className="inline-flex items-center gap-1.5 whitespace-nowrap text-sm">
      <span aria-hidden className={style.className}>{style.icon}</span>
      {t(`maintenance.requestStatuses.${status}`)}
    </span>
  );
}

const WORK_ORDER_STYLE: Record<WorkOrderStatus, { icon: string; className: string }> = {
  pending: { icon: "○", className: "text-ink-2" },
  assigned: { icon: "◔", className: "text-accent" },
  in_progress: { icon: "▶", className: "text-accent" },
  on_hold: { icon: "❚❚", className: "text-warning-ink" },
  completed: { icon: "✓", className: "text-good" },
  cancelled: { icon: "✕", className: "text-ink-2" },
};

export function WorkOrderStatusBadge({ status }: { status: WorkOrderStatus }) {
  const { t } = useTranslation();
  const style = WORK_ORDER_STYLE[status];
  return (
    <span className="inline-flex items-center gap-1.5 whitespace-nowrap text-sm">
      <span aria-hidden className={`text-xs ${style.className}`}>{style.icon}</span>
      {t(`maintenance.woStatuses.${status}`)}
    </span>
  );
}

export function OverdueBadge() {
  const { t } = useTranslation();
  return (
    <span className="inline-flex items-center gap-1 whitespace-nowrap rounded bg-critical-wash px-1.5 py-0.5 text-xs font-medium text-critical">
      <span aria-hidden>⏰</span>{t("maintenance.overdue")}
    </span>
  );
}

export function WorkTypeLabel({ type }: { type: "corrective" | "preventive" }) {
  const { t } = useTranslation();
  return (
    <span className="inline-flex items-center gap-1 whitespace-nowrap text-xs text-ink-2">
      <span aria-hidden>{type === "preventive" ? "↻" : "⚒"}</span>{t(`maintenance.workTypes.${type}`)}
    </span>
  );
}

export function InactiveBadge() {
  const { t } = useTranslation();
  return (
    <span className="inline-flex items-center gap-1 rounded bg-surface-2 px-1.5 py-0.5 text-xs font-medium text-ink-2">
      <span aria-hidden>❚❚</span>{t("plans.inactive")}
    </span>
  );
}
