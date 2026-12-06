import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useNavigate } from "react-router";

import { PRIORITIES, REQUEST_STATUSES, type MaintenanceRequest } from "../api/types";
import { useCompany } from "../company/CompanyContext";
import { useUrlFilters } from "../components/SectionLayout";
import { Alert, Button, EmptyState, PageHeader, Pagination, SelectField, Spinner } from "../components/ui";
import { ArchivedBadge } from "../equipment/badges";
import { errorMessage, fmt } from "../i18n";
import { useRequests, type RequestFilters } from "./api";
import { PriorityBadge, RequestStatusBadge } from "./badges";
import { personName } from "./components";

const PAGE_SIZE = 25;
const FILTER_KEYS = ["search", "status", "priority", "mine"] as const;

function useFilters(): [RequestFilters, (patch: Partial<Record<string, string | null>>) => void] {
  const [params, update] = useUrlFilters();
  return [{
    search: params.get("search") ?? undefined,
    status: params.get("status") ?? undefined,
    priority: params.get("priority") ?? undefined,
    mine: params.get("mine") === "true" || undefined,
    limit: PAGE_SIZE,
    offset: Math.max(0, Number(params.get("offset")) || 0),
  }, update];
}

function Row({ item }: { item: MaintenanceRequest }) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const tz = useCompany().company.timezone;
  return (
    <tr className="cursor-pointer hover:bg-surface-2" onClick={() => navigate(item.id)}>
      <td className="whitespace-nowrap px-3 py-2.5 font-mono text-sm">
        <Link to={item.id} className="font-medium text-accent hover:underline" onClick={(e) => e.stopPropagation()}>
          {item.reference}
        </Link>
      </td>
      <td className="px-3 py-2.5">
        <span className="font-medium">{item.title}</span>
        <span className="block text-xs text-ink-2">
          <span className="font-mono">{item.equipment.asset_code}</span> · {item.equipment.name}
          {item.equipment.archived && <span className="ml-1"><ArchivedBadge /></span>}
        </span>
      </td>
      <td className="px-3 py-2.5"><PriorityBadge priority={item.priority} /></td>
      <td className="px-3 py-2.5"><RequestStatusBadge status={item.status} /></td>
      <td className="hidden px-3 py-2.5 text-sm md:table-cell">{personName(item.requested_by, t("maintenance.unknownPerson"))}</td>
      <td className="hidden whitespace-nowrap px-3 py-2.5 text-sm text-ink-2 lg:table-cell">{fmt.day(item.created_at, tz)}</td>
    </tr>
  );
}

function Card({ item }: { item: MaintenanceRequest }) {
  const tz = useCompany().company.timezone;
  return (
    <li>
      <Link to={item.id} className="block rounded-lg border border-line bg-surface p-3 hover:bg-surface-2">
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0">
            <p className="font-mono text-sm font-medium text-accent">{item.reference}</p>
            <p className="font-medium">{item.title}</p>
            <p className="truncate text-xs text-ink-2">{item.equipment.asset_code} · {item.equipment.name}</p>
          </div>
          <PriorityBadge priority={item.priority} />
        </div>
        <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-ink-2">
          <RequestStatusBadge status={item.status} />
          <span>{fmt.day(item.created_at, tz)}</span>
        </div>
      </Link>
    </li>
  );
}

export function RequestsListPage() {
  const { t } = useTranslation();
  const { can } = useCompany();
  const [filters, update] = useFilters();
  const [search, setSearch] = useState(filters.search ?? "");
  const list = useRequests(filters);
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

  const newButton = can("maintenance_request.create") && (
    <Link to="new" className="inline-flex items-center gap-1 rounded-md bg-accent px-3.5 py-2 text-sm font-medium text-accent-ink hover:opacity-90">
      <span aria-hidden>+</span> {t("requests.new")}
    </Link>
  );

  return (
    <div className="space-y-4">
      <PageHeader title={t("requests.title")}
        subtitle={list.data ? t("requests.count", { count: list.data.total }) : t("requests.subtitle")}
        actions={newButton} />

      <section aria-label={t("maintenance.filters")} className="grid grid-cols-2 gap-3 rounded-lg border border-line bg-surface p-3
        lg:grid-cols-[2fr_1fr_1fr]">
        <div className="col-span-2 space-y-1.5 lg:col-span-1">
          <label htmlFor="request-search" className="block text-sm font-medium">{t("maintenance.search")}</label>
          <input id="request-search" type="search" value={search} maxLength={100}
            placeholder={t("maintenance.searchPlaceholder")} onChange={(e) => setSearch(e.target.value)}
            className="block w-full rounded-md border border-line bg-surface px-3 py-2 text-sm placeholder:text-ink-2
              focus:border-accent focus:outline-2 focus:outline-accent/30" />
        </div>
        <SelectField label={t("maintenance.status")} value={filters.status ?? ""}
          onChange={(e) => update({ status: e.target.value || null })}>
          <option value="">{t("common.all")}</option>
          {REQUEST_STATUSES.map((s) => <option key={s} value={s}>{t(`maintenance.requestStatuses.${s}`)}</option>)}
        </SelectField>
        <SelectField label={t("maintenance.priority")} value={filters.priority ?? ""}
          onChange={(e) => update({ priority: e.target.value || null })}>
          <option value="">{t("common.all")}</option>
          {PRIORITIES.map((p) => <option key={p} value={p}>{t(`maintenance.priorities.${p}`)}</option>)}
        </SelectField>
        <div className="col-span-2 flex flex-wrap items-center justify-between gap-2 lg:col-span-3">
          <label className="inline-flex items-center gap-2 text-sm">
            <input type="checkbox" checked={!!filters.mine} className="size-4 accent-[var(--accent)]"
              onChange={(e) => update({ mine: e.target.checked ? "true" : null })} />
            {t("requests.mine")}
          </label>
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
          : <EmptyState title={t("requests.empty")} body={t("requests.emptyBody")} action={newButton || undefined} />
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
                  <th scope="col" className="hidden px-3 py-2 font-medium md:table-cell">{t("requests.requestedBy")}</th>
                  <th scope="col" className="hidden px-3 py-2 font-medium lg:table-cell">{t("maintenance.columns.created")}</th>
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
