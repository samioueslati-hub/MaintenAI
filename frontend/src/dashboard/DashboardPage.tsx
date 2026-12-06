import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";

import { api, download } from "../api/client";
import type { Dashboard } from "../api/types";
import { useCompany } from "../company/CompanyContext";
import { Alert, Button, Card, Spinner } from "../components/ui";
import { errorMessage, fmt } from "../i18n";
import { HorizontalBars, Meter } from "./charts";
import { rangeFor, validRange, type PeriodSelection, type Preset } from "./period";

const PRESETS: { value: Preset; key: string }[] = [
  { value: "7", key: "dashboard.last7" },
  { value: "30", key: "dashboard.last30" },
  { value: "90", key: "dashboard.last90" },
  { value: "mtd", key: "dashboard.monthToDate" },
  { value: "custom", key: "dashboard.custom" },
];

function PeriodPicker({ value, onChange, timeZone }: {
  value: PeriodSelection;
  onChange: (next: PeriodSelection) => void;
  timeZone: string;
}) {
  const { t } = useTranslation();
  const initial = rangeFor(value, timeZone);
  const [from, setFrom] = useState(initial.from ?? "");
  const [to, setTo] = useState(initial.to ?? "");
  const custom = value.preset === "custom";

  return (
    <div className="flex flex-wrap items-end gap-3">
      <div role="radiogroup" aria-label={t("dashboard.period")}
        className="inline-flex flex-wrap rounded-md border border-line bg-surface p-0.5">
        {PRESETS.map((p) => (
          <button key={p.value} type="button" role="radio" aria-checked={value.preset === p.value}
            onClick={() => (p.value === "custom" ? onChange({ preset: "custom", from, to }) : onChange({ preset: p.value }))}
            className={`rounded px-2.5 py-1 text-sm transition ${
              value.preset === p.value ? "bg-surface-2 font-semibold" : "text-ink-2 hover:text-ink"}`}>
            {t(p.key)}
          </button>
        ))}
      </div>
      {custom && (
        <form className="flex items-end gap-2" onSubmit={(e) => {
          e.preventDefault();
          onChange({ preset: "custom", from, to });
        }}>
          <label className="text-xs text-ink-2">
            {t("dashboard.from")}
            <input type="date" value={from} max={to || undefined} onChange={(e) => setFrom(e.target.value)}
              className="mt-0.5 block rounded-md border border-line bg-surface px-2 py-1 text-sm text-ink" />
          </label>
          <label className="text-xs text-ink-2">
            {t("dashboard.to")}
            <input type="date" value={to} min={from || undefined} onChange={(e) => setTo(e.target.value)}
              className="mt-0.5 block rounded-md border border-line bg-surface px-2 py-1 text-sm text-ink" />
          </label>
          <Button type="submit" variant="secondary" disabled={!validRange(from, to)}>{t("dashboard.apply")}</Button>
        </form>
      )}
    </div>
  );
}

function Stat({ label, value, detail, alert, children }: {
  label: string;
  value: ReactNode;
  detail?: ReactNode;
  /** A critical figure: shown with an icon and its own label, never colour alone. */
  alert?: string;
  children?: ReactNode;
}) {
  return (
    <div className="rounded-lg border border-line bg-surface p-4">
      <p className="text-sm text-ink-2">{label}</p>
      <p className="mt-1 text-2xl font-semibold tracking-tight">{value}</p>
      {alert && (
        <p className="mt-1 inline-flex items-center gap-1 rounded bg-critical-wash px-1.5 py-0.5 text-xs font-medium text-critical">
          <span aria-hidden>⚠</span>
          {alert}
        </p>
      )}
      {detail && <p className="mt-1 text-xs text-ink-2">{detail}</p>}
      {children && <div className="mt-2">{children}</div>}
    </div>
  );
}

function hours(value: number | null): string {
  return value == null ? "—" : `${fmt.number(value)} h`;
}

const EXPORTS = [
  { path: "work-orders", key: "dashboard.exportWorkOrders", needs: "work_order.view", dated: true },
  { path: "interventions", key: "dashboard.exportInterventions", needs: "work_order.view", dated: true },
  { path: "inventory-transactions", key: "dashboard.exportTransactions", needs: "spare_part.view", dated: true },
  { path: "spare-parts", key: "dashboard.exportParts", needs: "spare_part.view", dated: false },
] as const;

function Exports({ range }: { range: { from?: string; to?: string } }) {
  const { t } = useTranslation();
  const { company, can } = useCompany();
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const available = EXPORTS.filter((e) => can("report.export", e.needs));
  if (available.length === 0) return null;

  async function run(path: string, dated: boolean) {
    setBusy(path);
    setError(null);
    try {
      await download(`/companies/${company.id}/reports/${path}.csv`, dated ? range : undefined);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(null);
    }
  }

  return (
    <Card title={t("dashboard.exports")}>
      {error && <div className="mb-3"><Alert>{error}</Alert></div>}
      <div className="flex flex-wrap gap-2">
        {available.map((e) => (
          <Button key={e.path} variant="secondary" disabled={busy !== null} onClick={() => void run(e.path, e.dated)}>
            <span aria-hidden>↓</span> {busy === e.path ? t("dashboard.exporting") : t(e.key)}
          </Button>
        ))}
      </div>
    </Card>
  );
}

function DashboardBody({ data }: { data: Dashboard }) {
  const { t } = useTranslation();
  const { work_orders: wo, requests, preventive: pm, reliability: rel, costs, inventory } = data;
  const statusData = (Object.keys(wo.open_by_status) as (keyof typeof wo.open_by_status)[]).map((s) => ({
    label: t(`status.${s}`), value: wo.open_by_status[s],
  }));
  const costData = [
    { label: t("dashboard.labor"), value: Number(costs.labor_cost) },
    { label: t("dashboard.parts"), value: Number(costs.parts_cost) },
    { label: t("dashboard.other"), value: Number(costs.other_cost) },
  ];

  return (
    <div className="space-y-6">
      <section aria-labelledby="now-heading" className="space-y-3">
        <h2 id="now-heading" className="text-xs font-semibold uppercase tracking-wide text-ink-2">{t("dashboard.now")}</h2>
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
          <Stat label={t("dashboard.openWorkOrders")} value={fmt.number(wo.open_total)}
            alert={wo.overdue > 0 ? t("dashboard.overdueCount", { count: wo.overdue }) : undefined} />
          <Stat label={t("dashboard.awaitingReview")} value={fmt.number(requests.awaiting_review)}
            detail={requests.approved_not_converted > 0
              ? t("dashboard.approvedNotConverted", { count: requests.approved_not_converted }) : undefined} />
          <Stat label={t("dashboard.plansOverdue")} value={fmt.number(pm.plans_overdue)}
            detail={t("dashboard.plansDueSoon", { count: pm.plans_due_next_7_days })}
            alert={pm.open_overdue > 0 ? t("dashboard.preventiveOverdue", { count: pm.open_overdue }) : undefined} />
          <Stat label={t("dashboard.lowStock")} value={fmt.number(inventory.low_stock)}
            detail={t("dashboard.stockValue", { value: fmt.money(inventory.stock_value) })} />
        </div>
      </section>

      <section aria-labelledby="flow-heading" className="space-y-3">
        <h2 id="flow-heading" className="text-xs font-semibold uppercase tracking-wide text-ink-2">{t("dashboard.flows")}</h2>
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
          <Stat label={t("dashboard.completed")} value={fmt.number(wo.completed)}
            detail={`${t("dashboard.created")} : ${fmt.number(wo.created)} · ${t("dashboard.cancelled", { count: wo.cancelled })}`} />
          <Stat label={t("dashboard.compliance")}
            value={pm.compliance_percent == null ? "—" : `${fmt.number(pm.compliance_percent)} %`}
            detail={pm.due > 0 ? t("dashboard.complianceDetail", { done: pm.completed_on_time, due: pm.due })
              : t("dashboard.noPreventiveDue")}>
            {pm.compliance_percent != null && <Meter value={pm.compliance_percent} label={t("dashboard.compliance")} />}
          </Stat>
          <Stat label={t("dashboard.availability")}
            value={rel.availability_percent == null ? "—" : `${fmt.number(rel.availability_percent)} %`}
            detail={t("dashboard.downtime", { total: fmt.number(rel.downtime_hours), unplanned: fmt.number(rel.unplanned_downtime_hours) })}>
            {rel.availability_percent != null && <Meter value={rel.availability_percent} label={t("dashboard.availability")} />}
          </Stat>
          <Stat label={t("dashboard.failures")} value={fmt.number(rel.corrective_created)}
            detail={t("dashboard.failuresDetail", { done: rel.corrective_completed })} />
          <Stat label={t("dashboard.mttr")} value={hours(rel.mttr_hours)} detail={t("dashboard.mttrHint")} />
          <Stat label={t("dashboard.response")} value={hours(rel.mean_response_hours)} detail={t("dashboard.responseHint")} />
          <Stat label={t("dashboard.mtbf")} value={hours(rel.mtbf_hours)}
            detail={`${t("dashboard.mtbfHint")} · ${t("dashboard.availabilityHint", { count: rel.active_equipment })}`} />
          <Stat label={t("dashboard.costs")} value={fmt.money(costs.total_cost)}
            detail={t("dashboard.costsDetail", { count: costs.interventions, hours: fmt.number(costs.labor_minutes / 60) })} />
        </div>
      </section>

      <div className="grid gap-4 lg:grid-cols-2">
        <Card title={t("dashboard.openByStatus")}>
          <HorizontalBars data={statusData} categoryLabel={t("dashboard.openByStatus")}
            valueLabel={t("dashboard.openWorkOrders")} />
        </Card>
        <Card title={t("dashboard.costs")} actions={
          <span className="tabular text-sm text-ink-2">{t("dashboard.total")} : {fmt.money(costs.total_cost)}</span>}>
          <HorizontalBars data={costData} categoryLabel={t("dashboard.costs")} valueLabel={t("dashboard.amount")}
            format={fmt.money} valueWidth={84} />
        </Card>
        <Card title={t("dashboard.topEquipment")}>
          {data.top_equipment.length === 0 ? (
            <p className="text-sm text-ink-2">{t("dashboard.topEquipmentEmpty")}</p>
          ) : (
            <HorizontalBars labelWidth={140} categoryLabel={t("nav.equipment")} valueLabel={t("dashboard.correctiveCount")}
              data={data.top_equipment.map((e) => ({
                label: e.asset_code, value: e.corrective_work_orders,
                note: `${e.name} · ${t("dashboard.downtimeHours")} : ${fmt.number(e.downtime_hours)}`,
              }))} />
          )}
        </Card>
        <Card title={t("dashboard.technicians")}>
          {data.technicians.length === 0 ? (
            <p className="text-sm text-ink-2">{t("dashboard.techniciansEmpty")}</p>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead>
                  <tr className="text-left text-xs text-ink-2">
                    <th scope="col" className="py-1 font-medium">{t("dashboard.technician")}</th>
                    <th scope="col" className="py-1 text-right font-medium">{t("dashboard.openAssigned")}</th>
                    <th scope="col" className="py-1 text-right font-medium">{t("dashboard.completedInPeriod")}</th>
                    <th scope="col" className="py-1 text-right font-medium">{t("dashboard.laborTime")}</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-line">
                  {data.technicians.map((row) => (
                    <tr key={row.technician.membership_id}>
                      <th scope="row" className="py-1.5 text-left font-normal">{row.technician.full_name ?? "—"}</th>
                      <td className="tabular py-1.5 text-right">{row.open_assigned}</td>
                      <td className="tabular py-1.5 text-right">{row.completed}</td>
                      <td className="tabular py-1.5 text-right">{hours(row.labor_minutes / 60)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>
      </div>
    </div>
  );
}

export function DashboardPage() {
  const { t } = useTranslation();
  const { company } = useCompany();
  const [selection, setSelection] = useState<PeriodSelection>({ preset: "30" });
  const range = rangeFor(selection, company.timezone);
  const query = useQuery({
    queryKey: ["dashboard", company.id, range.from, range.to],
    queryFn: ({ signal }) => api<Dashboard>(`/companies/${company.id}/dashboard`, { query: range, signal }),
    placeholderData: keepPreviousData,
    enabled: selection.preset !== "custom" || validRange(range.from, range.to),
  });
  const data = query.data;

  return (
    <div className="mx-auto max-w-7xl space-y-5">
      <header className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-xl font-semibold">{t("dashboard.title")}</h1>
          {data && (
            <p className="text-sm text-ink-2">
              {t("dashboard.subtitle", { from: fmt.date(data.period.from), to: fmt.date(data.period.to), tz: data.period.timezone })}
              {" · "}
              {t("dashboard.generatedAt", { time: fmt.time(data.generated_at, data.period.timezone) })}
            </p>
          )}
        </div>
        <Button variant="secondary" onClick={() => void query.refetch()} disabled={query.isFetching}>
          <span aria-hidden>↻</span> {t("dashboard.refresh")}
        </Button>
      </header>
      <PeriodPicker value={selection} onChange={setSelection} timeZone={company.timezone} />
      {query.error && <Alert>{errorMessage(query.error)}</Alert>}
      {query.isPending && !query.error && <Spinner label={t("common.loading")} />}
      {data && (
        <div className={query.isFetching ? "opacity-70 transition-opacity" : undefined} aria-busy={query.isFetching}>
          <DashboardBody data={data} />
        </div>
      )}
      <Exports range={range} />
    </div>
  );
}
