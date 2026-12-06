import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useNavigate } from "react-router";

import { PRIORITIES, WORK_ORDER_STATUSES, WORK_TYPES, type WorkOrder } from "../api/types";
import { useCompany } from "../company/CompanyContext";
import { useUrlFilters } from "../components/SectionLayout";
import { Alert, Button, EmptyState, PageHeader, Pagination, SelectField, Spinner } from "../components/ui";
import { errorMessage, fmt } from "../i18n";
import { useWorkOrders, type WorkOrderFilters } from "./api";
import { OverdueBadge, PriorityBadge, WorkOrderStatusBadge, WorkTypeLabel } from "./badges";
import { dueDay } from "./time";

const PAGE_SIZE = 25;
const FILTER_KEYS = ["search", "status", "priority", "work_type", "mine", "overdue"] as const;

function useFilters(): [WorkOrderFilters, (patch: Partial<Record<string, string | null>>) => void] {
  const [params, update] = useUrlFilters();
  return [{
    search: params.get("search") ?? undefined,
    status: params.get("status") ?? undefined,
    priority: params.get("priority") ?? undefined,
    work_type: params.get("work_type") ?? undefined,
    mine: params.get("mine") === "true" || undefined,
    overdue: params.get("overdue") === "true" || undefined,
    limit: PAGE_SIZE,
    offset: Math.max(0, Number(params.get("offset")) || 0),
  }, update];
}

function Assignees({ wo }: { wo: WorkOrder }) {
  const { t } = useTranslation();
  if (wo.assignees.length === 0) return <span className="text-ink-2">{t("maintenance.unassigned")}</span>;
  return <>{wo.assignees.map((a) => a.full_name ?? "—").join(", ")}</>;
}

function Due({ wo }: { wo: WorkOrder }) {
  const tz = useCompany().company.timezone;
  if (!wo.due_at) return <span className="text-ink-2">—</span>;
  return (
    <span className="inline-flex flex-wrap items-center gap-1.5">
      <span className={wo.is_overdue ? "font-medium text-critical" : ""}>{fmt.date(dueDay(wo.due_at, tz))}</span>
      {wo.is_overdue && <OverdueBadge />}
    </span>
  );
}

function Progress({ wo }: { wo: WorkOrder }) {
  const { t } = useTranslation();
  if (wo.task_count === 0) return <span className="text-ink-2">—</span>;
  return (
    <span className="tabular" title={t("workOrders.tasksDone", { done: wo.tasks_completed, total: wo.task_count })}>
      {wo.tasks_completed}/{wo.task_count}
    </span>
  );
}

function Row({ wo }: { wo: WorkOrder }) {
  const navigate = useNavigate();
  return (
    <tr className="cursor-pointer hover:bg-surface-2" onClick={() => navigate(wo.id)}>
      <td className="whitespace-nowrap px-3 py-2.5 font-mono text-sm">
        <Link to={wo.id} className="font-medium text-accent hover:underline" onClick={(e) => e.stopPropagation()}>
          {wo.reference}
        </Link>
        <span className="block font-sans"><WorkTypeLabel type={wo.work_type} /></span>
      </td>
      <td className="px-3 py-2.5">
        <span className="font-medium">{wo.title}</span>
        <span className="block text-xs text-ink-2"><span className="font-mono">{wo.equipment.asset_code}</span> · {wo.equipment.name}</span>
      </td>
      <td className="px-3 py-2.5"><PriorityBadge priority={wo.priority} /></td>
      <td className="px-3 py-2.5"><WorkOrderStatusBadge status={wo.status} /></td>
      <td className="hidden px-3 py-2.5 text-sm md:table-cell"><Assignees wo={wo} /></td>
      <td className="hidden whitespace-nowrap px-3 py-2.5 text-sm lg:table-cell"><Due wo={wo} /></td>
      <td className="hidden px-3 py-2.5 text-right text-sm xl:table-cell"><Progress wo={wo} /></td>
    </tr>
  );
}

function Card({ wo }: { wo: WorkOrder }) {
  return (
    <li>
      <Link to={wo.id} className="block rounded-lg border border-line bg-surface p-3 hover:bg-surface-2">
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0">
            <p className="font-mono text-sm font-medium text-accent">{wo.reference}</p>
            <p className="font-medium">{wo.title}</p>
            <p className="truncate text-xs text-ink-2">{wo.equipment.asset_code} · {wo.equipment.name}</p>
          </div>
          <PriorityBadge priority={wo.priority} />
        </div>
        <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-ink-2">
          <WorkOrderStatusBadge status={wo.status} />
          <Due wo={wo} />
          <span><Assignees wo={wo} /></span>
        </div>
      </Link>
    </li>
  );
}

export function WorkOrdersListPage() {
  const { t } = useTranslation();
  const { can } = useCompany();
  const [filters, update] = useFilters();
  const [search, setSearch] = useState(filters.search ?? "");
  const list = useWorkOrders(filters);
  const filtered = FILTER_KEYS.some((key) => filters[key]);

  // Back / forward (or a link) may change the URL's search: the box follows it.
  useEffect(() => {
    const url = filters.search ?? "";
    setSearch((current) => (current.trim() === url ? current : url));
  }, [filters.search]);

  useEffect(() => {
    const value = search.trim();
    if (value === (filters.search ?? "")) return;
    const timer = setTimeout(() => update({ search: value || null }), 300);
    return () => clearTimeout(timer);
  }, [search]); // eslint-disable-line react-hooks/exhaustive-deps

  const newButton = can("work_order.create") && (
    <Link to="new" className="inline-flex items-center gap-1 rounded-md bg-accent px-3.5 py-2 text-sm font-medium text-accent-ink hover:opacity-90">
      <span aria-hidden>+</span> {t("workOrders.new")}
    </Link>
  );

  return (
    <div className="space-y-4">
      <PageHeader title={t("workOrders.title")}
        subtitle={list.data ? t("workOrders.count", { count: list.data.total }) : t("workOrders.subtitle")}
        actions={newButton} />

      <section aria-label={t("maintenance.filters")} className="grid grid-cols-2 gap-3 rounded-lg border border-line bg-surface p-3
        lg:grid-cols-[2fr_1fr_1fr_1fr]">
        <div className="col-span-2 space-y-1.5 lg:col-span-1">
          <label htmlFor="wo-search" className="block text-sm font-medium">{t("maintenance.search")}</label>
          <input id="wo-search" type="search" value={search} maxLength={100}
            placeholder={t("maintenance.searchPlaceholder")} onChange={(e) => setSearch(e.target.value)}
            className="block w-full rounded-md border border-line bg-surface px-3 py-2 text-sm placeholder:text-ink-2
              focus:border-accent focus:outline-2 focus:outline-accent/30" />
        </div>
        <SelectField label={t("maintenance.status")} value={filters.status ?? ""}
          onChange={(e) => update({ status: e.target.value || null })}>
          <option value="">{t("common.all")}</option>
          {WORK_ORDER_STATUSES.map((s) => <option key={s} value={s}>{t(`maintenance.woStatuses.${s}`)}</option>)}
        </SelectField>
        <SelectField label={t("maintenance.priority")} value={filters.priority ?? ""}
          onChange={(e) => update({ priority: e.target.value || null })}>
          <option value="">{t("common.all")}</option>
          {PRIORITIES.map((p) => <option key={p} value={p}>{t(`maintenance.priorities.${p}`)}</option>)}
        </SelectField>
        <SelectField label={t("maintenance.fields.workType")} value={filters.work_type ?? ""}
          onChange={(e) => update({ work_type: e.target.value || null })}>
          <option value="">{t("common.all")}</option>
          {WORK_TYPES.map((w) => <option key={w} value={w}>{t(`maintenance.workTypes.${w}`)}</option>)}
        </SelectField>
        <div className="col-span-2 flex flex-wrap items-center justify-between gap-2 lg:col-span-4">
          <div className="flex flex-wrap gap-x-5 gap-y-2">
            <label className="inline-flex items-center gap-2 text-sm">
              <input type="checkbox" checked={!!filters.mine} className="size-4 accent-[var(--accent)]"
                onChange={(e) => update({ mine: e.target.checked ? "true" : null })} />
              {t("workOrders.mine")}
            </label>
            <label className="inline-flex items-center gap-2 text-sm">
              <input type="checkbox" checked={!!filters.overdue} className="size-4 accent-[var(--accent)]"
                onChange={(e) => update({ overdue: e.target.checked ? "true" : null })} />
              {t("workOrders.overdueOnly")}
            </label>
          </div>
          {filtered && (
            <Button variant="ghost" onClick={() => {
              setSearch("");
              update(Object.fromEntries(FILTER_KEYS.map((k) => [k, null])));
            }}>
              {t("maintenance.resetFilters")}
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
          ? <EmptyState title={t("maintenance.noMatch")} body={t("maintenance.noMatchBody")} />
          : <EmptyState title={t("workOrders.empty")} body={t("workOrders.emptyBody")} action={newButton || undefined} />
      )}
      {list.data && list.data.items.length > 0 && (
        <div aria-busy={list.isFetching} className={list.isPlaceholderData ? "opacity-70" : undefined}>
          <div className="hidden overflow-hidden rounded-lg border border-line bg-surface sm:block">
            <table className="w-full text-left">
              <thead className="whitespace-nowrap border-b border-line bg-surface-2 text-xs uppercase tracking-wide text-ink-2">
                <tr>
                  <th scope="col" className="px-3 py-2 font-medium">{t("maintenance.columns.reference")}</th>
                  <th scope="col" className="px-3 py-2 font-medium">{t("maintenance.columns.subject")}</th>
                  <th scope="col" className="px-3 py-2 font-medium">{t("maintenance.priority")}</th>
                  <th scope="col" className="px-3 py-2 font-medium">{t("maintenance.status")}</th>
                  <th scope="col" className="hidden px-3 py-2 font-medium md:table-cell">{t("maintenance.fields.assignees")}</th>
                  <th scope="col" className="hidden px-3 py-2 font-medium lg:table-cell">{t("maintenance.fields.dueDate")}</th>
                  <th scope="col" className="hidden px-3 py-2 text-right font-medium xl:table-cell">{t("maintenance.fields.checklist")}</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-line">
                {list.data.items.map((wo) => <Row key={wo.id} wo={wo} />)}
              </tbody>
            </table>
          </div>
          <ul className="space-y-2 sm:hidden">
            {list.data.items.map((wo) => <Card key={wo.id} wo={wo} />)}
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
