import { useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { Link, useParams, useSearchParams } from "react-router";

import type { Equipment } from "../api/types";
import { useCompany } from "../company/CompanyContext";
import { Alert, Button, Card, ConfirmDialog, EmptyState, PageHeader, Pagination, Spinner, useToast } from "../components/ui";
import { errorMessage, fmt } from "../i18n";
import { useEquipment, useEquipmentAction, useHistory } from "./api";
import { ArchivedBadge, CriticalityBadge, StatusBadge } from "./badges";
import { DocumentsPanel } from "./DocumentsPanel";
import { QrPanel } from "./QrPanel";

type Tab = "overview" | "documents" | "qr" | "history";

function Detail({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="space-y-0.5">
      <dt className="text-xs text-ink-2">{label}</dt>
      <dd className="text-sm">{children || "—"}</dd>
    </div>
  );
}

function Overview({ equipment: e }: { equipment: Equipment }) {
  const { t } = useTranslation();
  const tz = useCompany().company.timezone;
  const group = (g: Equipment["department"]) => g && (g.archived ? t("equipment.groupArchived", { name: g.name }) : g.name);
  return (
    <Card>
      <dl className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
        <Detail label={t("equipment.fields.status")}><StatusBadge status={e.status} /></Detail>
        <Detail label={t("equipment.fields.criticality")}><CriticalityBadge criticality={e.criticality} /></Detail>
        <Detail label={t("equipment.fields.location")}>{e.location}</Detail>
        <Detail label={t("equipment.fields.department_id")}>{group(e.department)}</Detail>
        <Detail label={t("equipment.fields.category_id")}>{group(e.category)}</Detail>
        <Detail label={t("equipment.fields.installation_date")}>{e.installation_date && fmt.date(e.installation_date)}</Detail>
        <Detail label={t("equipment.fields.manufacturer")}>{e.manufacturer}</Detail>
        <Detail label={t("equipment.fields.model")}>{e.model}</Detail>
        <Detail label={t("equipment.fields.serial_number")}>
          {e.serial_number && <span className="font-mono">{e.serial_number}</span>}
        </Detail>
      </dl>
      {e.description && (
        <div className="mt-5 border-t border-line pt-4">
          <p className="mb-1 text-xs text-ink-2">{t("equipment.fields.description")}</p>
          <p className="whitespace-pre-line text-sm">{e.description}</p>
        </div>
      )}
      <p className="mt-5 border-t border-line pt-3 text-xs text-ink-2">
        {t("equipment.detail.createdAt", { date: fmt.day(e.created_at, tz) })} ·{" "}
        {t("equipment.detail.updatedAt", { date: fmt.day(e.updated_at, tz) })}
      </p>
    </Card>
  );
}

function History({ equipment }: { equipment: Equipment }) {
  const { t } = useTranslation();
  const tz = useCompany().company.timezone;
  const [offset, setOffset] = useState(0);
  const history = useHistory(equipment.id, offset, true);
  if (history.isPending) return <Spinner label={t("common.loading")} />;
  if (history.error) return <Alert>{errorMessage(history.error)}</Alert>;
  const { totals, items, total, limit } = history.data;
  const cost = Number(totals.labor_cost) + Number(totals.other_cost) + Number(totals.parts_cost);
  return (
    <div className="space-y-4">
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {[
          [t("equipment.history.workOrders"), fmt.number(totals.work_orders)],
          [`${t("equipment.history.corrective")} / ${t("equipment.history.preventive")}`,
            `${totals.corrective} / ${totals.preventive}`],
          [t("equipment.history.laborTime"), `${fmt.number(totals.labor_minutes / 60)} h`],
          [t("equipment.history.cost"), fmt.money(cost)],
        ].map(([label, value]) => (
          <div key={label} className="rounded-lg border border-line bg-surface p-3">
            <p className="text-xs text-ink-2">{label}</p>
            <p className="tabular text-lg font-semibold">{value}</p>
          </div>
        ))}
      </div>
      {items.length === 0 ? <EmptyState title={t("equipment.history.empty")} /> : (
        <Card>
          <ul className="divide-y divide-line">
            {items.map((h) => (
              <li key={h.work_order_id} className="flex flex-wrap items-start justify-between gap-2 py-2.5">
                <div className="min-w-0">
                  <p className="font-medium">
                    <Link to={`../../work-orders/${h.work_order_id}`} relative="path"
                      className="font-mono text-sm text-accent hover:underline">{h.reference}</Link> {h.title}
                  </p>
                  <p className="text-xs text-ink-2">
                    {t(`equipment.history.types.${h.work_type}`)} · {fmt.day(h.completed_at ?? h.created_at, tz)}
                    {h.technicians.length > 0 && ` · ${h.technicians.map((p) => p.full_name ?? "—").join(", ")}`}
                  </p>
                  {h.completion_summary && <p className="mt-1 text-sm">{h.completion_summary}</p>}
                </div>
                <div className="text-right text-sm">
                  <p>{t(`equipment.history.woStatuses.${h.status}`, { defaultValue: h.status })}</p>
                  <p className="tabular text-xs text-ink-2">
                    {fmt.money(Number(h.labor_cost) + Number(h.other_cost) + Number(h.parts_cost))}
                  </p>
                </div>
              </li>
            ))}
          </ul>
          <div className="mt-3"><Pagination total={total} limit={limit} offset={offset} onChange={setOffset} /></div>
        </Card>
      )}
    </div>
  );
}

export function EquipmentDetailPage() {
  const { t } = useTranslation();
  const { equipmentId = "" } = useParams();
  const { can, company } = useCompany();
  const toast = useToast();
  const [params, setParams] = useSearchParams();
  const equipment = useEquipment(equipmentId);
  const action = useEquipmentAction(equipmentId);
  const [confirmArchive, setConfirmArchive] = useState(false);

  const tabs: { id: Tab; label: string; show: boolean }[] = [
    { id: "overview", label: t("equipment.detail.tabs.overview"), show: true },
    { id: "documents", label: t("equipment.detail.tabs.documents", { count: equipment.data?.document_count ?? 0 }), show: true },
    { id: "qr", label: t("equipment.detail.tabs.qr"), show: true },
    { id: "history", label: t("equipment.detail.tabs.history"), show: can("work_order.view") },
  ];
  const requested = params.get("tab") as Tab | null;
  const tab: Tab = tabs.some((x) => x.id === requested && x.show) ? requested! : "overview";

  const back = (
    <Link to=".." relative="path" className="text-sm text-ink-2 hover:text-ink hover:underline">
      ← {t("equipment.detail.back")}
    </Link>
  );
  if (equipment.isPending) return <Spinner label={t("common.loading")} />;
  if (equipment.error) return <div className="space-y-3">{back}<Alert>{errorMessage(equipment.error)}</Alert></div>;
  const e = equipment.data;
  const manage = can("equipment.manage");

  return (
    <div className="space-y-4">
      <PageHeader back={back}
        title={<><span className="font-mono">{e.asset_code}</span> · {e.name}</>}
        subtitle={<span className="inline-flex flex-wrap items-center gap-3">
          <StatusBadge status={e.status} /><CriticalityBadge criticality={e.criticality} />
          {e.archived_at && <ArchivedBadge />}
        </span>}
        actions={<>
          {/* Phase 3.4: report a fault on this equipment (the API requires it to be active). */}
          {can("maintenance_request.create") && !e.archived_at && (
            <Link to={`../../requests/new?equipment_id=${e.id}`} relative="path"
              className="rounded-md border border-line bg-surface px-3.5 py-2 text-sm font-medium hover:bg-surface-2">
              {t("equipment.detail.reportFault")}
            </Link>
          )}
          {manage && (e.archived_at ? (
          <Button variant="secondary" disabled={action.isPending}
            onClick={() => action.mutate("restore", { onSuccess: () => toast(t("equipment.detail.restored")) })}>
            {t("common.restore")}
          </Button>
        ) : (
          <>
            <Link to="edit" className="rounded-md bg-accent px-3.5 py-2 text-sm font-medium text-accent-ink hover:opacity-90">
              {t("common.edit")}
            </Link>
            <Button variant="secondary" onClick={() => { action.reset(); setConfirmArchive(true); }}>
              {t("common.archive")}
            </Button>
          </>
        ))}
        </>} />
      {e.archived_at && (
        <Alert tone="info">{t("equipment.detail.archivedBanner", { date: fmt.day(e.archived_at, company.timezone) })}</Alert>
      )}
      {action.error && !confirmArchive && <Alert>{errorMessage(action.error)}</Alert>}

      <div role="tablist" aria-label={e.asset_code} className="flex gap-1 overflow-x-auto overflow-y-hidden border-b border-line">
        {tabs.filter((x) => x.show).map((x) => (
          <button key={x.id} type="button" role="tab" aria-selected={tab === x.id} aria-controls={`panel-${x.id}`}
            id={`tab-${x.id}`} onClick={() => setParams(x.id === "overview" ? {} : { tab: x.id }, { replace: true })}
            className={`-mb-px whitespace-nowrap border-b-2 px-3 py-2 text-sm ${
              tab === x.id ? "border-accent font-semibold" : "border-transparent text-ink-2 hover:text-ink"}`}>
            {x.label}
          </button>
        ))}
      </div>
      <div role="tabpanel" id={`panel-${tab}`} aria-labelledby={`tab-${tab}`}>
        {tab === "overview" && <Overview equipment={e} />}
        {tab === "documents" && <DocumentsPanel equipment={e} />}
        {tab === "qr" && <QrPanel equipment={e} />}
        {tab === "history" && <History equipment={e} />}
      </div>

      <ConfirmDialog open={confirmArchive} title={t("equipment.detail.archiveTitle", { code: e.asset_code })}
        body={t("equipment.detail.archiveBody")} confirmLabel={t("common.archive")} busy={action.isPending}
        error={action.error ? errorMessage(action.error) : null} onClose={() => setConfirmArchive(false)}
        onConfirm={() => action.mutate("archive", {
          onSuccess: () => {
            toast(t("equipment.detail.archived"));
            setConfirmArchive(false);
          },
        })} />
    </div>
  );
}
