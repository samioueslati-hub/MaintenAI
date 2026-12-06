import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useNavigate } from "react-router";

import type { SparePart } from "../api/types";
import { useCompany } from "../company/CompanyContext";
import { useUrlFilters } from "../components/SectionLayout";
import { Alert, Button, EmptyState, PageHeader, Pagination, Spinner } from "../components/ui";
import { ArchivedBadge } from "../equipment/badges";
import { errorMessage, fmt } from "../i18n";
import { useLowStockCount, useParts, type PartFilters } from "./api";
import { StockBadge } from "./badges";

const PAGE_SIZE = 25;
const FILTER_KEYS = ["search", "low_stock", "include_archived"] as const;

function useFilters(): [PartFilters, (patch: Partial<Record<string, string | null>>) => void] {
  const [params, update] = useUrlFilters();
  return [{
    search: params.get("search") ?? undefined,
    low_stock: params.get("low_stock") === "true" || undefined,
    include_archived: params.get("include_archived") === "true" || undefined,
    limit: PAGE_SIZE,
    offset: Math.max(0, Number(params.get("offset")) || 0),
  }, update];
}

function Quantity({ part }: { part: SparePart }) {
  const tone = part.archived_at ? "text-ink-2" : part.quantity_on_hand < 0 || (part.is_low_stock && part.quantity_on_hand === 0)
    ? "text-critical" : part.is_low_stock ? "text-warning-ink" : "";
  return <span className={`tabular font-semibold ${tone}`}>{fmt.number(part.quantity_on_hand)}</span>;
}

function Row({ part }: { part: SparePart }) {
  const navigate = useNavigate();
  return (
    <tr className="cursor-pointer hover:bg-surface-2" onClick={() => navigate(part.id)}>
      <td className="px-3 py-2.5 whitespace-nowrap font-mono text-sm">
        <Link to={part.id} className="font-medium text-accent hover:underline" onClick={(e) => e.stopPropagation()}>
          {part.part_number}
        </Link>
      </td>
      <td className="px-3 py-2.5">
        <span className="font-medium">{part.name}</span>
        {part.archived_at && <span className="ml-2"><ArchivedBadge /></span>}
      </td>
      <td className="px-3 py-2.5 text-right"><Quantity part={part} /></td>
      <td className="tabular px-3 py-2.5 text-right text-sm text-ink-2">{fmt.number(part.minimum_stock)}</td>
      <td className="px-3 py-2.5"><StockBadge part={part} /></td>
      <td className="tabular hidden px-3 py-2.5 text-right text-sm md:table-cell">{fmt.money(part.unit_cost)}</td>
      <td className="tabular hidden px-3 py-2.5 text-right text-sm lg:table-cell">{fmt.money(part.stock_value)}</td>
      <td className="hidden px-3 py-2.5 text-sm xl:table-cell">{part.storage_location ?? "—"}</td>
    </tr>
  );
}

function Card({ part }: { part: SparePart }) {
  const { t } = useTranslation();
  return (
    <li>
      <Link to={part.id} className="block rounded-lg border border-line bg-surface p-3 hover:bg-surface-2">
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0">
            <p className="font-mono text-sm font-medium text-accent">{part.part_number}</p>
            <p className="truncate font-medium">{part.name}</p>
          </div>
          <div className="text-right">
            <Quantity part={part} />
            <p className="text-xs text-ink-2">{t("inventory.columns.minimum")} {fmt.number(part.minimum_stock)}</p>
          </div>
        </div>
        <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-ink-2">
          <StockBadge part={part} />
          {part.storage_location && <span>{part.storage_location}</span>}
          <span className="tabular">{fmt.money(part.stock_value)}</span>
          {part.archived_at && <ArchivedBadge />}
        </div>
      </Link>
    </li>
  );
}

export function PartsListPage() {
  const { t } = useTranslation();
  const { can } = useCompany();
  const [filters, update] = useFilters();
  const [search, setSearch] = useState(filters.search ?? "");
  const list = useParts(filters);
  const lowCount = useLowStockCount();
  const filtered = FILTER_KEYS.some((key) => filters[key]);

  useEffect(() => {
    const value = search.trim();
    if (value === (filters.search ?? "")) return;
    const timer = setTimeout(() => update({ search: value || null }), 300);
    return () => clearTimeout(timer);
  }, [search]); // eslint-disable-line react-hooks/exhaustive-deps

  const newButton = can("spare_part.manage") && (
    <Link to="new" className="inline-flex items-center gap-1 rounded-md bg-accent px-3.5 py-2 text-sm font-medium text-accent-ink hover:opacity-90">
      <span aria-hidden>+</span> {t("inventory.new")}
    </Link>
  );

  return (
    <div className="space-y-4">
      <PageHeader title={t("inventory.title")}
        subtitle={list.data ? t("inventory.count", { count: list.data.total }) : t("inventory.subtitle")}
        actions={newButton} />

      {!!lowCount.data && !filters.low_stock && (
        <div role="status" className="flex flex-wrap items-center justify-between gap-2 rounded-md bg-warning-wash px-3 py-2 text-sm text-warning-ink">
          <span><span aria-hidden>▼ </span>{t("inventory.lowStockAlert", { count: lowCount.data })}</span>
          <button type="button" className="font-medium underline" onClick={() => update({ low_stock: "true" })}>
            {t("inventory.showLowStock")}
          </button>
        </div>
      )}

      <section aria-label={t("inventory.filters")} className="space-y-3 rounded-lg border border-line bg-surface p-3">
        <div className="space-y-1.5">
          <label htmlFor="part-search" className="block text-sm font-medium">{t("inventory.search")}</label>
          <input id="part-search" type="search" value={search} maxLength={100}
            placeholder={t("inventory.searchPlaceholder")} onChange={(e) => setSearch(e.target.value)}
            className="block w-full rounded-md border border-line bg-surface px-3 py-2 text-sm placeholder:text-ink-2
              focus:border-accent focus:outline-2 focus:outline-accent/30" />
        </div>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap gap-x-5 gap-y-2">
            <label className="inline-flex items-center gap-2 text-sm">
              <input type="checkbox" checked={!!filters.low_stock}
                onChange={(e) => update({ low_stock: e.target.checked ? "true" : null })}
                className="size-4 accent-[var(--accent)]" />
              {t("inventory.lowStockOnly")}
            </label>
            <label className="inline-flex items-center gap-2 text-sm">
              <input type="checkbox" checked={!!filters.include_archived}
                onChange={(e) => update({ include_archived: e.target.checked ? "true" : null })}
                className="size-4 accent-[var(--accent)]" />
              {t("inventory.includeArchived")}
            </label>
          </div>
          {filtered && (
            <Button variant="ghost" onClick={() => {
              setSearch("");
              update(Object.fromEntries(FILTER_KEYS.map((k) => [k, null])));
            }}>
              {t("inventory.resetFilters")}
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
          ? <EmptyState title={t("inventory.noMatch")} body={t("inventory.noMatchBody")} />
          : <EmptyState title={t("inventory.empty")} body={t("inventory.emptyBody")} action={newButton || undefined} />
      )}
      {list.data && list.data.items.length > 0 && (
        <div aria-busy={list.isFetching} className={list.isPlaceholderData ? "opacity-70" : undefined}>
          <div className="hidden overflow-hidden rounded-lg border border-line bg-surface sm:block">
            <table className="w-full text-left">
              <thead className="whitespace-nowrap border-b border-line bg-surface-2 text-xs uppercase tracking-wide text-ink-2">
                <tr>
                  <th scope="col" className="px-3 py-2 font-medium">{t("inventory.columns.partNumber")}</th>
                  <th scope="col" className="px-3 py-2 font-medium">{t("inventory.columns.name")}</th>
                  <th scope="col" className="px-3 py-2 text-right font-medium">{t("inventory.columns.onHand")}</th>
                  <th scope="col" className="px-3 py-2 text-right font-medium">{t("inventory.columns.minimum")}</th>
                  <th scope="col" className="px-3 py-2 font-medium"><span className="sr-only">{t("inventory.badges.low")}</span></th>
                  <th scope="col" className="hidden px-3 py-2 text-right font-medium md:table-cell">{t("inventory.columns.unitCost")}</th>
                  <th scope="col" className="hidden px-3 py-2 text-right font-medium lg:table-cell">{t("inventory.columns.value")}</th>
                  <th scope="col" className="hidden px-3 py-2 font-medium xl:table-cell">{t("inventory.columns.location")}</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-line">
                {list.data.items.map((part) => <Row key={part.id} part={part} />)}
              </tbody>
            </table>
          </div>
          <ul className="space-y-2 sm:hidden">
            {list.data.items.map((part) => <Card key={part.id} part={part} />)}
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
