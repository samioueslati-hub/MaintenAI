import type { TFunction } from "i18next";

import type { MaintenancePlan } from "../api/types";

/** "Tous les mois", "Tous les 3 mois", "Tous les 10 jours"… (i18next plurals on the interval). */
export function frequencyLabel(t: TFunction, plan: Pick<MaintenancePlan, "frequency" | "interval_value">): string {
  return t(`plans.every.${plan.frequency}`, { count: plan.interval_value });
}
