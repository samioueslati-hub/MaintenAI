import { useTranslation } from "react-i18next";

import type { Criticality, EquipmentStatus } from "../api/types";

/**
 * Status and criticality are state, not series: each badge pairs a shape/icon with its
 * label so meaning never depends on colour alone (data-viz status rule).
 */
const STATUS_STYLE: Record<EquipmentStatus, { icon: string; className: string }> = {
  operational: { icon: "●", className: "text-good" },
  maintenance: { icon: "◐", className: "text-warning-ink" },
  out_of_service: { icon: "■", className: "text-critical" },
};

export function StatusBadge({ status }: { status: EquipmentStatus }) {
  const { t } = useTranslation();
  const style = STATUS_STYLE[status];
  return (
    <span className="inline-flex items-center gap-1.5 whitespace-nowrap text-sm">
      <span aria-hidden className={style.className}>{style.icon}</span>
      {t(`equipment.statuses.${status}`)}
    </span>
  );
}

/** Ordered levels: bars filled 1–4 plus the word; high/critical are emphasised. */
const LEVEL: Record<Criticality, number> = { low: 1, medium: 2, high: 3, critical: 4 };

/** Also used for work priorities (same four levels): pass their `label` and `srPrefix`. */
export function CriticalityBadge({ criticality, label: custom, srPrefix }: {
  criticality: Criticality;
  label?: string;
  srPrefix?: string;
}) {
  const { t } = useTranslation();
  const level = LEVEL[criticality];
  const tone = criticality === "critical" ? "bg-critical-wash text-critical"
    : criticality === "high" ? "bg-warning-wash text-warning-ink" : "bg-surface-2 text-ink-2";
  const label = custom ?? t(`equipment.criticalities.${criticality}`);
  return (
    <span className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded px-1.5 py-0.5 text-xs font-medium ${tone}`}
      title={custom ? undefined : t("equipment.criticalityLabel", { value: label })}>
      <span aria-hidden className="flex items-end gap-px">
        {[1, 2, 3, 4].map((n) => (
          <span key={n} className={`w-0.5 rounded-sm ${n <= level ? "bg-current" : "bg-current opacity-25"}`}
            style={{ height: 3 + n * 2 }} />
        ))}
      </span>
      <span className="sr-only">{srPrefix ?? t("equipment.criticality")} : </span>
      {label}
    </span>
  );
}

export function ArchivedBadge() {
  const { t } = useTranslation();
  return (
    <span className="inline-flex items-center gap-1 rounded bg-surface-2 px-1.5 py-0.5 text-xs font-medium text-ink-2">
      <span aria-hidden>⌫</span>
      {t("common.archived")}
    </span>
  );
}
