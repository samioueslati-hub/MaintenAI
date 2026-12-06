import { useTranslation } from "react-i18next";

import type { SparePart, TransactionType } from "../api/types";

/**
 * Stock level is state: each badge pairs an icon with its word, never colour alone.
 * Negative and out-of-stock are critical, low stock is a warning, archived parts show none.
 */
export function StockBadge({ part }: { part: SparePart }) {
  const { t } = useTranslation();
  if (part.archived_at) return null;
  const level = part.quantity_on_hand < 0 ? "negative" : part.quantity_on_hand === 0 && part.is_low_stock ? "out"
    : part.is_low_stock ? "low" : null;
  if (!level) return null;
  const style = level === "low" ? "bg-warning-wash text-warning-ink" : "bg-critical-wash text-critical";
  const icon = level === "low" ? "▼" : level === "out" ? "⊘" : "⚠";
  return (
    <span className={`inline-flex items-center gap-1 whitespace-nowrap rounded px-1.5 py-0.5 text-xs font-medium ${style}`}>
      <span aria-hidden>{icon}</span>
      {t(`inventory.badges.${level}`)}
    </span>
  );
}

const TYPE_ICON: Record<TransactionType, string> = {
  opening_balance: "◇",
  receipt: "↓",
  consumption: "↑",
  return: "↩",
  adjustment: "±",
};

export function MovementType({ type }: { type: TransactionType }) {
  const { t } = useTranslation();
  return (
    <span className="inline-flex items-center gap-1.5 whitespace-nowrap text-sm">
      <span aria-hidden className="w-3 text-center text-ink-2">{TYPE_ICON[type]}</span>
      {t(`inventory.types.${type}`)}
    </span>
  );
}
