import { useTranslation } from "react-i18next";

import { SectionLayout } from "../components/SectionLayout";

/** Section tabs shared by the equipment pages (list, departments, categories, scan). */
export function EquipmentLayout() {
  const { t } = useTranslation();
  return (
    <SectionLayout label={t("equipment.sections")} tabs={[
      { to: ".", label: t("equipment.tabs.list") },
      { to: "departments", label: t("equipment.tabs.departments") },
      { to: "categories", label: t("equipment.tabs.categories") },
      { to: "scan", label: t("equipment.tabs.scan") },
    ]} />
  );
}
