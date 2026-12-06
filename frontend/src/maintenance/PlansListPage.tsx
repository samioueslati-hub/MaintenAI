import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useNavigate } from "react-router";

import type { GenerateResult, MaintenancePlan } from "../api/types";
import { useCompany } from "../company/CompanyContext";
import { useUrlFilters } from "../components/SectionLayout";
import { Alert, Button, ConfirmDialog, EmptyState, PageHeader, Pagination, SelectField, Spinner, useToast } from "../components/ui";
import { addDays, todayIn } from "../dashboard/period";
import { errorMessage, fmt } from "../i18n";
import { useGenerateDue, usePlans, type PlanFilters } from "./api";
import { InactiveBadge } from "./badges";
import { personName } from "./components";
import { frequencyLabel } from "./plan-format";

const PAGE_SIZE = 25;
const FILTER_KEYS = ["search", "is_active", "due_soon"] as const;

function useFilters(today: string): [PlanFilters & { due_soon?: boolean }, (patch: Partial<Record<string, string | null>>) => void] {
  const [params, update] = useUrlFilters();
  const active = params.get("is_active");
  const dueSoon = params.get("due_soon") === "true";
  return [{
    search: params.get("search") ?? undefined,
    is_active: active === "true" ? true : active === "false" ? false : undefined,
    due_before: dueSoon ? addDays(today, 7) : undefined,
    due_soon: dueSoon || undefined,
    limit: PAGE_SIZE,
    offset: Math.max(0, Number(params.get("offset")) || 0),
  }, update];
}

function NextDue({ plan, today }: { plan: MaintenancePlan; today: string }) {
  const { t } = useTranslation();
  const late = plan.is_active && plan.next_due_date < today;
  return (
    <span className={late ? "font-medium text-critical" : ""}>
      {fmt.date(plan.next_due_date)}
      {late && <span className="ml-1 text-xs">({t("plans.late")})</span>}
    </span>
  );
}

function Row({ plan, today }: { plan: MaintenancePlan; today: string }) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  return (
    <tr className={`cursor-pointer hover:bg-surface-2 ${plan.is_active ? "" : "text-ink-2"}`} onClick={() => navigate(plan.id)}>
      <td className="px-3 py-2.5">
        <Link to={plan.id} className="font-medium text-accent hover:underline" onClick={(e) => e.stopPropagation()}>{plan.name}</Link>
        {!plan.is_active && <span className="ml-2"><InactiveBadge /></span>}
        <span className="block text-xs text-ink-2"><span className="font-mono">{plan.equipment.asset_code}</span> · {plan.equipment.name}</span>
      </td>
      <td className="whitespace-nowrap px-3 py-2.5 text-sm">{frequencyLabel(t, plan)}</td>
      <td className="whitespace-nowrap px-3 py-2.5 text-sm"><NextDue plan={plan} today={today} /></td>
      <td className="hidden px-3 py-2.5 text-sm md:table-cell">{plan.assigned_to ? personName(plan.assigned_to, "—") : "—"}</td>
      <td className="tabular hidden px-3 py-2.5 text-right text-sm lg:table-cell">{plan.tasks.length}</td>
      <td className="tabular hidden px-3 py-2.5 text-right text-sm lg:table-cell">{plan.work_order_count}</td>
    </tr>
  );
}

function Card({ plan, today }: { plan: MaintenancePlan; today: string }) {
  const { t } = useTranslation();
  return (
    <li>
      <Link to={plan.id} className="block rounded-lg border border-line bg-surface p-3 hover:bg-surface-2">
        <p className="font-medium">{plan.name}</p>
        <p className="truncate text-xs text-ink-2">{plan.equipment.asset_code} · {plan.equipment.name}</p>
        <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-ink-2">
          <span>{frequencyLabel(t, plan)}</span>
          <span>{t("plans.next")} <NextDue plan={plan} today={today} /></span>
          {!plan.is_active && <InactiveBadge />}
        </div>
      </Link>
    </li>
  );
}

function GenerateDueButton() {
  const { t } = useTranslation();
  const toast = useToast();
  const generate = useGenerateDue();
  const [open, setOpen] = useState(false);
  const [result, setResult] = useState<GenerateResult | null>(null);
  return (
    <>
      <Button variant="secondary" onClick={() => { generate.reset(); setResult(null); setOpen(true); }}>
        <span aria-hidden>↻</span> {t("plans.generateDue")}
      </Button>
      <ConfirmDialog open={open} title={t("plans.generateDueTitle")} confirmLabel={result ? t("common.close") : t("plans.generate")}
        busy={generate.isPending} error={generate.error ? errorMessage(generate.error) : null}
        onClose={() => setOpen(false)}
        body={result ? (
          <div className="space-y-1">
            <p>{t("plans.generatedCount", { count: result.generated.filter((g) => g.created).length })}</p>
            {result.skipped_overdue > 0 && <p>{t("plans.skippedOverdue", { count: result.skipped_overdue })}</p>}
            {result.generated.length > 0 && (
              <ul className="list-disc pl-5">
                {result.generated.map((g) => (
                  <li key={g.work_order_id}>
                    <Link to={`../work-orders/${g.work_order_id}`} relative="path" className="text-accent hover:underline">{g.reference}</Link>
                    {" · "}{fmt.date(g.due_date)}{!g.created && ` (${t("plans.alreadyExisted")})`}
                  </li>
                ))}
              </ul>
            )}
          </div>
        ) : t("plans.generateDueBody")}
        onConfirm={() => {
          if (result) return setOpen(false);
          generate.mutate(undefined, {
            onSuccess: (r) => {
              setResult(r);
              toast(t("plans.generatedCount", { count: r.generated.filter((g) => g.created).length }));
            },
          });
        }} />
    </>
  );
}

export function PlansListPage() {
  const { t } = useTranslation();
  const { can, company } = useCompany();
  const today = todayIn(company.timezone);
  const [filters, update] = useFilters(today);
  const [search, setSearch] = useState(filters.search ?? "");
  const { due_soon: _dueSoon, ...query } = filters;
  const list = usePlans(query);
  const filtered = !!(filters.search || filters.is_active !== undefined || filters.due_soon);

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

  const manage = can("maintenance_plan.manage");
  const newButton = manage && (
    <Link to="new" className="inline-flex items-center gap-1 rounded-md bg-accent px-3.5 py-2 text-sm font-medium text-accent-ink hover:opacity-90">
      <span aria-hidden>+</span> {t("plans.new")}
    </Link>
  );

  return (
    <div className="space-y-4">
      <PageHeader title={t("plans.title")}
        subtitle={list.data ? t("plans.count", { count: list.data.total }) : t("plans.subtitle")}
        actions={<>{manage && can("work_order.create") && <GenerateDueButton />}{newButton}</>} />

      <section aria-label={t("maintenance.filters")} className="grid grid-cols-2 gap-3 rounded-lg border border-line bg-surface p-3
        lg:grid-cols-[2fr_1fr]">
        <div className="col-span-2 space-y-1.5 lg:col-span-1">
          <label htmlFor="plan-search" className="block text-sm font-medium">{t("maintenance.search")}</label>
          <input id="plan-search" type="search" value={search} maxLength={100}
            placeholder={t("plans.searchPlaceholder")} onChange={(e) => setSearch(e.target.value)}
            className="block w-full rounded-md border border-line bg-surface px-3 py-2 text-sm placeholder:text-ink-2
              focus:border-accent focus:outline-2 focus:outline-accent/30" />
        </div>
        <SelectField label={t("maintenance.status")} value={filters.is_active === undefined ? "" : String(filters.is_active)}
          onChange={(e) => update({ is_active: e.target.value || null })}>
          <option value="">{t("common.all")}</option>
          <option value="true">{t("plans.activeOnly")}</option>
          <option value="false">{t("plans.inactiveOnly")}</option>
        </SelectField>
        <div className="col-span-2 flex flex-wrap items-center justify-between gap-2">
          <label className="inline-flex items-center gap-2 text-sm">
            <input type="checkbox" checked={!!filters.due_soon} className="size-4 accent-[var(--accent)]"
              onChange={(e) => update({ due_soon: e.target.checked ? "true" : null })} />
            {t("plans.dueSoon")}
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
          : <EmptyState title={t("plans.empty")} body={t("plans.emptyBody")} action={newButton || undefined} />
      )}
      {list.data && list.data.items.length > 0 && (
        <div aria-busy={list.isFetching} className={list.isPlaceholderData ? "opacity-70" : undefined}>
          <div className="hidden overflow-hidden rounded-lg border border-line bg-surface sm:block">
            <table className="w-full text-left">
              <thead className="whitespace-nowrap border-b border-line bg-surface-2 text-xs uppercase tracking-wide text-ink-2">
                <tr>
                  <th scope="col" className="px-3 py-2 font-medium">{t("plans.columns.plan")}</th>
                  <th scope="col" className="px-3 py-2 font-medium">{t("plans.fields.frequency")}</th>
                  <th scope="col" className="px-3 py-2 font-medium">{t("plans.fields.nextDue")}</th>
                  <th scope="col" className="hidden px-3 py-2 font-medium md:table-cell">{t("plans.fields.technician")}</th>
                  <th scope="col" className="hidden px-3 py-2 text-right font-medium lg:table-cell">{t("plans.columns.tasks")}</th>
                  <th scope="col" className="hidden px-3 py-2 text-right font-medium lg:table-cell">{t("plans.columns.workOrders")}</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-line">
                {list.data.items.map((plan) => <Row key={plan.id} plan={plan} today={today} />)}
              </tbody>
            </table>
          </div>
          <ul className="space-y-2 sm:hidden">
            {list.data.items.map((plan) => <Card key={plan.id} plan={plan} today={today} />)}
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
