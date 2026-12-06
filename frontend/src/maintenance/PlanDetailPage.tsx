import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useNavigate, useParams } from "react-router";

import type { MaintenancePlan } from "../api/types";
import { useCompany } from "../company/CompanyContext";
import { Alert, Button, Card, ConfirmDialog, PageHeader, Spinner, useToast } from "../components/ui";
import { todayIn } from "../dashboard/period";
import { ArchivedBadge } from "../equipment/badges";
import { errorMessage, fmt } from "../i18n";
import { usePlan, usePlanAction, useReplacePlanTasks, useWorkOrders } from "./api";
import { InactiveBadge, WorkOrderStatusBadge } from "./badges";
import { ChecklistEditor, Detail, personName } from "./components";
import { frequencyLabel } from "./plan-format";

function PlanChecklist({ plan, manage }: { plan: MaintenancePlan; manage: boolean }) {
  const { t } = useTranslation();
  const toast = useToast();
  const replace = useReplacePlanTasks(plan.id);
  const current = [...plan.tasks].sort((a, b) => a.sequence_number - b.sequence_number).map((task) => task.description);
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState<string[]>(current);
  return (
    <Card title={t("maintenance.fields.checklist")} actions={manage && !editing && (
      <Button variant="ghost" onClick={() => { setDraft(current); replace.reset(); setEditing(true); }}>{t("common.edit")}</Button>
    )}>
      {editing ? (
        <div className="space-y-3">
          <ChecklistEditor label={t("plans.checklistItems")} value={draft} onChange={setDraft} />
          <p className="text-xs text-ink-2">{t("plans.checklistNote")}</p>
          {replace.error && <Alert>{errorMessage(replace.error)}</Alert>}
          <div className="flex gap-2">
            <Button disabled={replace.isPending} onClick={() => replace.mutate(draft, {
              onSuccess: () => { toast(t("plans.checklistSaved")); setEditing(false); },
            })}>{t("common.save")}</Button>
            <Button variant="ghost" onClick={() => setEditing(false)}>{t("common.cancel")}</Button>
          </div>
        </div>
      ) : current.length === 0 ? <p className="text-sm text-ink-2">{t("plans.noTasks")}</p> : (
        <ol className="list-decimal space-y-1 pl-5 text-sm">
          {current.map((item, i) => <li key={`${i}-${item}`}>{item}</li>)}
        </ol>
      )}
    </Card>
  );
}

function GeneratedWorkOrders({ plan }: { plan: MaintenancePlan }) {
  const { t } = useTranslation();
  const { can } = useCompany();
  const [offset, setOffset] = useState(0);
  const visible = can("work_order.view") && plan.work_order_count > 0;
  const list = useWorkOrders({ plan_id: plan.id, limit: 10, offset }, visible);
  if (!visible) return null;
  return (
    <Card title={t("plans.generatedWorkOrders")}>
      {list.isPending && <Spinner label={t("common.loading")} />}
      {list.error && <Alert>{errorMessage(list.error)}</Alert>}
      {list.data && (
        <>
          <ul className="divide-y divide-line">
            {list.data.items.map((wo) => (
              <li key={wo.id} className="flex flex-wrap items-center justify-between gap-2 py-2 text-sm">
                <Link to={`../../work-orders/${wo.id}`} relative="path" className="text-accent hover:underline">
                  <span className="font-mono">{wo.reference}</span>
                  {wo.plan_due_date && ` · ${fmt.date(wo.plan_due_date)}`}
                </Link>
                <WorkOrderStatusBadge status={wo.status} />
              </li>
            ))}
          </ul>
          {list.data.total > 10 && (
            <div className="mt-2 flex justify-between text-sm">
              <Button variant="ghost" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - 10))}>{t("common.previous")}</Button>
              <Button variant="ghost" disabled={offset + 10 >= list.data.total} onClick={() => setOffset(offset + 10)}>{t("common.next")}</Button>
            </div>
          )}
        </>
      )}
    </Card>
  );
}

export function PlanDetailPage() {
  const { t } = useTranslation();
  const { planId = "" } = useParams();
  const { can, company } = useCompany();
  const toast = useToast();
  const navigate = useNavigate();
  const plan = usePlan(planId);
  const action = usePlanAction(planId);
  const [confirm, setConfirm] = useState<"delete" | "deactivate" | "generate" | null>(null);

  const back = (
    <Link to=".." relative="path" className="text-sm text-ink-2 hover:text-ink hover:underline">← {t("plans.back")}</Link>
  );
  if (plan.isPending) return <Spinner label={t("common.loading")} />;
  if (plan.error) return <div className="space-y-3">{back}<Alert>{errorMessage(plan.error)}</Alert></div>;
  const p = plan.data;
  const manage = can("maintenance_plan.manage");
  const generate = manage && can("work_order.create") && p.is_active;
  const today = todayIn(company.timezone);
  const late = p.is_active && p.next_due_date < today;

  function run(kind: "delete" | "deactivate" | "generate" | "activate") {
    action.mutate(kind, {
      onSuccess: (result) => {
        setConfirm(null);
        if (kind === "delete") {
          toast(t("plans.deleted"));
          navigate("..", { relative: "path", replace: true });
        } else if (kind === "generate" && result && typeof result === "object" && "generated" in result) {
          const wo = result.generated[0];
          toast(wo ? t(wo.created ? "plans.generatedOne" : "plans.alreadyGenerated", { reference: wo.reference }) : t("plans.nothingGenerated"));
        } else {
          toast(t(kind === "activate" ? "plans.activated" : "plans.deactivated"));
        }
      },
    });
  }

  return (
    <div className="space-y-4">
      <PageHeader back={back} title={p.name}
        subtitle={<span className="inline-flex flex-wrap items-center gap-3">
          <span>{frequencyLabel(t, p)}</span>
          {!p.is_active && <InactiveBadge />}
        </span>}
        actions={<>
          {generate && <Button onClick={() => { action.reset(); setConfirm("generate"); }}>{t("plans.generateNext")}</Button>}
          {manage && (
            <Link to="edit" className="rounded-md border border-line bg-surface px-3.5 py-2 text-sm font-medium hover:bg-surface-2">
              {t("common.edit")}
            </Link>
          )}
          {manage && (p.is_active
            ? <Button variant="secondary" onClick={() => { action.reset(); setConfirm("deactivate"); }}>{t("plans.deactivate")}</Button>
            : <Button variant="secondary" disabled={action.isPending} onClick={() => run("activate")}>{t("plans.activate")}</Button>)}
          {manage && p.work_order_count === 0 && (
            <Button variant="ghost" onClick={() => { action.reset(); setConfirm("delete"); }}>{t("common.delete")}</Button>
          )}
        </>} />

      {action.error && !confirm && <Alert>{errorMessage(action.error)}</Alert>}
      {!p.is_active && <Alert tone="info">{t("plans.inactiveBanner")}</Alert>}
      {late && <Alert>{t("plans.lateBanner", { date: fmt.date(p.next_due_date) })}</Alert>}

      <div className="grid gap-4 lg:grid-cols-[2fr_1fr]">
        <div className="space-y-4">
          <Card>
            <dl className="grid gap-4 sm:grid-cols-2">
              <Detail label={t("maintenance.fields.equipment")}>
                {can("equipment.view") ? (
                  <Link to={`../../equipment/${p.equipment.id}`} relative="path" className="text-accent hover:underline">
                    <span className="font-mono">{p.equipment.asset_code}</span> · {p.equipment.name}
                  </Link>
                ) : <><span className="font-mono">{p.equipment.asset_code}</span> · {p.equipment.name}</>}
                {p.equipment.archived && <span className="ml-2"><ArchivedBadge /></span>}
              </Detail>
              <Detail label={t("plans.fields.nextDue")}>
                <span className={late ? "font-medium text-critical" : ""}>{fmt.date(p.next_due_date)}</span>
              </Detail>
              <Detail label={t("plans.fields.startDate")}>{fmt.date(p.start_date)}</Detail>
              <Detail label={t("plans.fields.technician")}>{p.assigned_to ? personName(p.assigned_to, "—") : t("maintenance.nobody")}</Detail>
              <Detail label={t("plans.columns.workOrders")}>{fmt.number(p.work_order_count)}</Detail>
            </dl>
            {p.description && (
              <div className="mt-4 border-t border-line pt-3">
                <p className="mb-1 text-xs text-ink-2">{t("maintenance.fields.description")}</p>
                <p className="whitespace-pre-line text-sm">{p.description}</p>
              </div>
            )}
          </Card>
          <PlanChecklist plan={p} manage={manage} />
        </div>
        <GeneratedWorkOrders plan={p} />
      </div>

      <ConfirmDialog open={confirm !== null} danger={confirm === "delete"}
        title={confirm ? t(`plans.confirm.${confirm}Title`, { name: p.name }) : ""}
        body={confirm ? t(`plans.confirm.${confirm}Body`, { date: fmt.date(p.next_due_date) }) : ""}
        confirmLabel={confirm === "delete" ? t("common.delete") : confirm === "deactivate" ? t("plans.deactivate") : t("plans.generate")}
        busy={action.isPending} error={action.error ? errorMessage(action.error) : null}
        onClose={() => setConfirm(null)} onConfirm={() => confirm && run(confirm)} />
    </div>
  );
}
