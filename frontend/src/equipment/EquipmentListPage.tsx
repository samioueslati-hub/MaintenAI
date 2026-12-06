import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useNavigate } from "react-router";

import { CRITICALITIES, EQUIPMENT_STATUSES, type Equipment } from "../api/types";
import { useCompany } from "../company/CompanyContext";
import { useUrlFilters } from "../components/SectionLayout";
import { Alert, Button, EmptyState, PageHeader, Pagination, SelectField, Spinner } from "../components/ui";
import { errorMessage } from "../i18n";
import { useEquipmentList, useGroups, type EquipmentFilters } from "./api";
import { ArchivedBadge, CriticalityBadge, StatusBadge } from "./badges";

const PAGE_SIZE = 25;
const FILTER_KEYS = ["search", "status", "criticality", "department_id", "category_id", "include_archived"] as const;

function useFilters(): [EquipmentFilters, (patch: Partial<Record<string, string | null>>) => void] {
  const [params, update] = useUrlFilters();
  const filters: EquipmentFilters = {
    search: params.get("search") ?? undefined,
    status: params.get("status") ?? undefined,
    criticality: params.get("criticality") ?? undefined,
    department_id: params.get("department_id") ?? undefined,
    category_id: params.get("category_id") ?? undefined,
    include_archived: params.get("include_archived") === "true" || undefined,
    limit: PAGE_SIZE,
    offset: Math.max(0, Number(params.get("offset")) || 0),
  };
  return [filters, update];
}

function Row({ item }: { item: Equipment }) {
  const navigate = useNavigate();
  return (
    <tr className="cursor-pointer hover:bg-surface-2" onClick={() => navigate(item.id)}>
      <td className="px-3 py-2.5 whitespace-nowrap font-mono text-sm">
        <Link to={item.id} className="font-medium text-accent hover:underline" onClick={(e) => e.stopPropagation()}>
          {item.asset_code}
        </Link>
      </td>
      <td className="px-3 py-2.5">
        <span className="font-medium">{item.name}</span>
        {item.archived_at && <span className="ml-2"><ArchivedBadge /></span>}
        {(item.manufacturer || item.model) && (
          <span className="block text-xs text-ink-2">{[item.manufacturer, item.model].filter(Boolean).join(" · ")}</span>
        )}
      </td>
      <td className="px-3 py-2.5"><StatusBadge status={item.status} /></td>
      <td className="px-3 py-2.5"><CriticalityBadge criticality={item.criticality} /></td>
      <td className="hidden px-3 py-2.5 text-sm md:table-cell">{item.department?.name ?? "—"}</td>
      <td className="hidden px-3 py-2.5 text-sm lg:table-cell">{item.category?.name ?? "—"}</td>
      <td className="hidden px-3 py-2.5 text-sm xl:table-cell">{item.location ?? "—"}</td>
      <td className="tabular hidden px-3 py-2.5 text-right text-sm sm:table-cell">{item.document_count}</td>
    </tr>
  );
}

function Card({ item }: { item: Equipment }) {
  return (
    <li>
      <Link to={item.id} className="block rounded-lg border border-line bg-surface p-3 hover:bg-surface-2">
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0">
            <p className="font-mono text-sm font-medium text-accent">{item.asset_code}</p>
            <p className="truncate font-medium">{item.name}</p>
          </div>
          <CriticalityBadge criticality={item.criticality} />
        </div>
        <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-ink-2">
          <StatusBadge status={item.status} />
          {item.department && <span>{item.department.name}</span>}
          {item.location && <span>{item.location}</span>}
          {item.archived_at && <ArchivedBadge />}
        </div>
      </Link>
    </li>
  );
}

export function EquipmentListPage() {
  const { t } = useTranslation();
  const { can } = useCompany();
  const [filters, update] = useFilters();
  const [search, setSearch] = useState(filters.search ?? "");
  const list = useEquipmentList(filters);
  const departments = useGroups("departments");
  const categories = useGroups("equipment-categories");
  const filtered = FILTER_KEYS.some((key) => filters[key]);

  // Debounced search: one request per pause, not per keystroke.
  useEffect(() => {
    const value = search.trim();
    if (value === (filters.search ?? "")) return;
    const timer = setTimeout(() => update({ search: value || null }), 300);
    return () => clearTimeout(timer);
  }, [search]); // eslint-disable-line react-hooks/exhaustive-deps

  const newButton = can("equipment.manage") && (
    <Link to="new" className="inline-flex items-center gap-1 rounded-md bg-accent px-3.5 py-2 text-sm font-medium text-accent-ink hover:opacity-90">
      <span aria-hidden>+</span> {t("equipment.new")}
    </Link>
  );

  return (
    <div className="space-y-4">
      <PageHeader title={t("equipment.title")}
        subtitle={list.data ? t("equipment.count", { count: list.data.total }) : t("equipment.subtitle")}
        actions={newButton} />

      <section aria-label={t("equipment.filters")} className="grid grid-cols-2 gap-3 rounded-lg border border-line bg-surface p-3
        lg:grid-cols-[2fr_1fr_1fr_1fr_1fr]">
        <div className="col-span-2 space-y-1.5 lg:col-span-1">
          <label htmlFor="equipment-search" className="block text-sm font-medium">{t("equipment.search")}</label>
          <input id="equipment-search" type="search" value={search} maxLength={100}
            placeholder={t("equipment.searchPlaceholder")} onChange={(e) => setSearch(e.target.value)}
            className="block w-full rounded-md border border-line bg-surface px-3 py-2 text-sm placeholder:text-ink-2
              focus:border-accent focus:outline-2 focus:outline-accent/30" />
        </div>
        <SelectField label={t("equipment.status")} value={filters.status ?? ""}
          onChange={(e) => update({ status: e.target.value || null })}>
          <option value="">{t("common.all")}</option>
          {EQUIPMENT_STATUSES.map((s) => <option key={s} value={s}>{t(`equipment.statuses.${s}`)}</option>)}
        </SelectField>
        <SelectField label={t("equipment.criticality")} value={filters.criticality ?? ""}
          onChange={(e) => update({ criticality: e.target.value || null })}>
          <option value="">{t("common.all")}</option>
          {CRITICALITIES.map((c) => <option key={c} value={c}>{t(`equipment.criticalities.${c}`)}</option>)}
        </SelectField>
        <SelectField label={t("equipment.department")} value={filters.department_id ?? ""}
          onChange={(e) => update({ department_id: e.target.value || null })}>
          <option value="">{t("common.all")}</option>
          {departments.data?.map((g) => <option key={g.id} value={g.id}>{g.name}</option>)}
        </SelectField>
        <SelectField label={t("equipment.category")} value={filters.category_id ?? ""}
          onChange={(e) => update({ category_id: e.target.value || null })}>
          <option value="">{t("common.all")}</option>
          {categories.data?.map((g) => <option key={g.id} value={g.id}>{g.name}</option>)}
        </SelectField>
        <div className="flex flex-wrap items-center justify-between gap-2 col-span-2 lg:col-span-5">
          <label className="inline-flex items-center gap-2 text-sm">
            <input type="checkbox" checked={!!filters.include_archived}
              onChange={(e) => update({ include_archived: e.target.checked ? "true" : null })}
              className="size-4 accent-[var(--accent)]" />
            {t("equipment.includeArchived")}
          </label>
          {filtered && (
            <Button variant="ghost" onClick={() => {
              setSearch("");
              update(Object.fromEntries(FILTER_KEYS.map((k) => [k, null])));
            }}>
              {t("equipment.resetFilters")}
            </Button>
          )}
        </div>
      </section>

      {list.error && (
        <Alert>
          {errorMessage(list.error)}{" "}
          <button type="button" className="underline" onClick={() => void list.refetch()}>{t("common.retry")}</button>
        </Alert>
      )}
      {list.isPending && <Spinner label={t("common.loading")} />}
      {list.data && list.data.items.length === 0 && (
        filtered
          ? <EmptyState title={t("equipment.noMatch")} body={t("equipment.noMatchBody")} />
          : <EmptyState title={t("equipment.empty")} body={t("equipment.emptyBody")} action={newButton || undefined} />
      )}
      {list.data && list.data.items.length > 0 && (
        <div aria-busy={list.isFetching} className={list.isPlaceholderData ? "opacity-70" : undefined}>
          <div className="hidden overflow-hidden rounded-lg border border-line bg-surface sm:block">
            <table className="w-full text-left">
              <thead className="border-b border-line bg-surface-2 text-xs uppercase tracking-wide text-ink-2">
                <tr>
                  <th scope="col" className="px-3 py-2 font-medium">{t("equipment.columns.code")}</th>
                  <th scope="col" className="px-3 py-2 font-medium">{t("equipment.columns.name")}</th>
                  <th scope="col" className="px-3 py-2 font-medium">{t("equipment.status")}</th>
                  <th scope="col" className="px-3 py-2 font-medium">{t("equipment.criticality")}</th>
                  <th scope="col" className="hidden px-3 py-2 font-medium md:table-cell">{t("equipment.department")}</th>
                  <th scope="col" className="hidden px-3 py-2 font-medium lg:table-cell">{t("equipment.category")}</th>
                  <th scope="col" className="hidden px-3 py-2 font-medium xl:table-cell">{t("equipment.columns.location")}</th>
                  <th scope="col" className="hidden px-3 py-2 text-right font-medium sm:table-cell">{t("equipment.columns.documents")}</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-line">
                {list.data.items.map((item) => <Row key={item.id} item={item} />)}
              </tbody>
            </table>
          </div>
          <ul className="space-y-2 sm:hidden">
            {list.data.items.map((item) => <Card key={item.id} item={item} />)}
          </ul>
        </div>
      )}
      {list.data && (
        <Pagination total={list.data.total} limit={PAGE_SIZE} offset={filters.offset}
          onChange={(offset) => update({ offset: offset ? String(offset) : null })} />
      )}
    </div>
  );
}
