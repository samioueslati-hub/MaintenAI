import { useTranslation } from "react-i18next";

import { SectionLayout } from "../components/SectionLayout";

/** Section tabs shared by the inventory pages (parts, valuation). */
export function InventoryLayout() {
  const { t } = useTranslation();
  return (
    <SectionLayout label={t("inventory.sections")} tabs={[
      { to: ".", label: t("inventory.tabs.parts") },
      { to: "valuation", label: t("inventory.tabs.valuation") },
    ]} />
  );
}
