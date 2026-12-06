import { useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { Link, useParams } from "react-router";

import type { WorkOrderComment, WorkOrderDetail, WorkOrderTarget, WorkOrderTask } from "../api/types";
import { useCompany } from "../company/CompanyContext";
import { Alert, Button, Card, ConfirmDialog, Dialog, PageHeader, Spinner, TextArea, useToast } from "../components/ui";
import { ArchivedBadge } from "../equipment/badges";
import { errorMessage, fmt } from "../i18n";
import { useAssignableMembers, useAssignment, useComments, useSaveComment, useTaskAction, useTransition, useWorkOrder } from "./api";
import { OverdueBadge, PriorityBadge, WorkOrderStatusBadge, WorkTypeLabel } from "./badges";
import { AssigneePicker, Detail, personName, Timeline } from "./components";
import { Interventions } from "./Interventions";
import { workOrderRights } from "./rules";
import { dueDay, isEndOfDay } from "./time";

const ACTION_LABEL: Record<WorkOrderTarget, string> = {
  in_progress: "workOrders.actions.start",
  on_hold: "workOrders.actions.hold",
  completed: "workOrders.actions.complete",
  cancelled: "workOrders.actions.cancel",
};

/** Transitions that ask for text (starting and resuming are done at once, without a dialog). */
type DialogTarget = Exclude<WorkOrderTarget, "in_progress">;

/** Hold (optional note) / complete (summary required) / cancel (reason required). */
function TransitionDialog({ workOrder, target, onClose }: {
  workOrder: WorkOrderDetail;
  target: DialogTarget;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const toast = useToast();
  const transition = useTransition(workOrder.id);
  const [text, setText] = useState("");
  const [error, setError] = useState<string | null>(null);
  const required = target === "completed" || target === "cancelled";
  const formId = "transition-form";

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (required && !text.trim()) {
      setError(t("maintenance.form.required"));
      return;
    }
    const value = text.trim() || null;
    try {
      await transition.mutateAsync(target === "completed"
        ? { status: target, completion_summary: value }
        : { status: target, note: value });
      toast(t(`workOrders.done.${target}`, { reference: workOrder.reference }));
      onClose();
    } catch {
      /* shown below */
    }
  }

  const label = t(ACTION_LABEL[target]);
  return (
    <Dialog open title={`${label} — ${workOrder.reference}`} onClose={onClose} footer={
      <>
        <Button variant="secondary" onClick={onClose} disabled={transition.isPending}>{t("common.cancel")}</Button>
        <Button type="submit" form={formId} variant={target === "cancelled" ? "danger" : "primary"} disabled={transition.isPending}>
          {label}
        </Button>
      </>
    }>
      <form id={formId} onSubmit={(e) => void submit(e)} noValidate className="space-y-3">
        {target === "completed" && workOrder.task_count > workOrder.tasks_completed && (
          <Alert tone="info">{t("workOrders.openTasksWarning", { count: workOrder.task_count - workOrder.tasks_completed })}</Alert>
        )}
        {(target === "completed" || target === "cancelled") && (
          <p className="text-sm text-ink-2">{t("workOrders.finalWarning")}</p>
        )}
        <TextArea label={t(target === "completed" ? "workOrders.summary" : target === "cancelled" ? "workOrders.cancelReason" : "workOrders.note")}
          required={required} maxLength={target === "completed" ? 10000 : 2000} value={text} error={error} autoFocus
          onChange={(e) => { setText(e.target.value); setError(null); }} />
        {transition.error && <Alert>{errorMessage(transition.error)}</Alert>}
      </form>
    </Dialog>
  );
}

function Assignees({ workOrder }: { workOrder: WorkOrderDetail }) {
  const { t } = useTranslation();
  const company = useCompany();
  const toast = useToast();
  const assignment = useAssignment(workOrder.id);
  const [picked, setPicked] = useState<string[]>([]);
  const rights = workOrderRights(workOrder, company);
  const tz = company.company.timezone;
  const assigned = workOrder.assignees.map((a) => a.membership_id);
  // Same cached query as the picker: offer the button only when someone is left to assign.
  const members = useAssignableMembers(rights.assign && company.can("user.view"));
  const available = members.data?.some((m) => !assigned.includes(m.membership_id)) ?? false;
  const add = () => picked[0] && assignment.mutate({ membershipId: picked[0] }, {
    onSuccess: () => { toast(t("workOrders.assigned")); setPicked([]); },
  });
  return (
    <Card title={t("maintenance.fields.assignees")}>
      {workOrder.assignees.length === 0 && <p className="text-sm text-ink-2">{t("maintenance.unassigned")}</p>}
      <ul className="space-y-1.5">
        {workOrder.assignees.map((a) => (
          <li key={a.membership_id} className="flex flex-wrap items-center justify-between gap-2 text-sm">
            <span>
              <span className="font-medium">{a.full_name ?? "—"}</span>
              {a.membership_id === company.membership_id && <span className="ml-1 text-xs text-accent">({t("workOrders.you")})</span>}
              <span className="block text-xs text-ink-2">
                {t("workOrders.assignedOn", { date: fmt.day(a.assigned_at, tz) })}
                {a.assigned_by && ` · ${personName(a.assigned_by, "—")}`}
              </span>
            </span>
            {rights.assign && (
              <Button variant="ghost" disabled={assignment.isPending}
                aria-label={t("workOrders.unassign", { name: a.full_name ?? "" })}
                onClick={() => assignment.mutate({ membershipId: a.membership_id, remove: true },
                  { onSuccess: () => toast(t("workOrders.unassigned")) })}>
                {t("workOrders.remove")}
              </Button>
            )}
          </li>
        ))}
      </ul>
      {rights.assign && (
        <div className="mt-3 space-y-2 border-t border-line pt-3">
          <AssigneePicker single value={picked} onChange={setPicked} legend={t("workOrders.addAssignee")}
            exclude={assigned} />
          {available && (
            <Button variant="secondary" disabled={!picked[0] || assignment.isPending} onClick={add}>{t("workOrders.assign")}</Button>
          )}
        </div>
      )}
      {assignment.error && <div className="mt-2"><Alert>{errorMessage(assignment.error)}</Alert></div>}
    </Card>
  );
}

function Checklist({ workOrder }: { workOrder: WorkOrderDetail }) {
  const { t } = useTranslation();
  const company = useCompany();
  const action = useTaskAction(workOrder.id);
  const [draft, setDraft] = useState("");
  const [deleting, setDeleting] = useState<WorkOrderTask | null>(null);
  const rights = workOrderRights(workOrder, company);
  const tz = company.company.timezone;
  const tasks = [...workOrder.tasks].sort((a, b) => a.sequence_number - b.sequence_number);

  function add(event: FormEvent) {
    event.preventDefault();
    const description = draft.trim();
    if (!description) return;
    action.mutate({ kind: "add", description }, { onSuccess: () => setDraft("") });
  }

  return (
    <Card title={t("maintenance.fields.checklist")}
      actions={tasks.length > 0 && <span className="tabular text-sm text-ink-2">{workOrder.tasks_completed}/{workOrder.task_count}</span>}>
      {tasks.length === 0 && <p className="text-sm text-ink-2">{t("workOrders.noTasks")}</p>}
      {rights.open && !rights.tickTasks && tasks.length > 0 && rights.worker && (
        <p className="mb-2 text-xs text-ink-2">{t("workOrders.tickWhenStarted")}</p>
      )}
      <ul className="space-y-1.5">
        {tasks.map((task) => (
          <li key={task.id} className="flex items-start justify-between gap-2">
            <label className={`inline-flex items-start gap-2 text-sm ${rights.tickTasks ? "cursor-pointer" : ""}`}>
              <input type="checkbox" className="mt-0.5 size-4 accent-[var(--accent)]" checked={task.is_completed}
                disabled={!rights.tickTasks || action.isPending}
                onChange={(e) => action.mutate({ kind: "toggle", taskId: task.id, is_completed: e.target.checked })} />
              <span>
                <span className={task.is_completed ? "text-ink-2 line-through" : ""}>{task.description}</span>
                {task.from_plan && <span className="ml-1 text-xs text-ink-2">({t("workOrders.fromPlan")})</span>}
                {task.is_completed && task.completed_at && (
                  <span className="block text-xs text-ink-2">
                    {personName(task.completed_by, "—")} · {fmt.dateTime(task.completed_at, tz)}
                  </span>
                )}
              </span>
            </label>
            {rights.manageTasks && (
              <button type="button" className="text-xs text-ink-2 hover:text-critical hover:underline"
                aria-label={t("maintenance.checklist.removeItem", { item: task.description })}
                onClick={() => { action.reset(); setDeleting(task); }}>
                {t("common.delete")}
              </button>
            )}
          </li>
        ))}
      </ul>
      {rights.manageTasks && (
        <form onSubmit={add} className="mt-3 flex gap-2 border-t border-line pt-3">
          <input value={draft} maxLength={2000} aria-label={t("workOrders.newTask")} placeholder={t("maintenance.checklist.placeholder")}
            onChange={(e) => setDraft(e.target.value)}
            className="block w-full rounded-md border border-line bg-surface px-3 py-2 text-sm placeholder:text-ink-2
              focus:border-accent focus:outline-2 focus:outline-accent/30" />
          <Button type="submit" variant="secondary" disabled={!draft.trim() || action.isPending}>{t("common.add")}</Button>
        </form>
      )}
      {action.error && !deleting && <div className="mt-2"><Alert>{errorMessage(action.error)}</Alert></div>}
      <ConfirmDialog open={!!deleting} danger title={t("workOrders.deleteTaskTitle")} body={deleting?.description}
        confirmLabel={t("common.delete")} busy={action.isPending}
        error={action.error ? errorMessage(action.error) : null} onClose={() => setDeleting(null)}
        onConfirm={() => deleting && action.mutate({ kind: "delete", taskId: deleting.id }, { onSuccess: () => setDeleting(null) })} />
    </Card>
  );
}

function CommentItem({ workOrder, comment }: { workOrder: WorkOrderDetail; comment: WorkOrderComment }) {
  const { t } = useTranslation();
  const company = useCompany();
  const save = useSaveComment(workOrder.id);
  const [editing, setEditing] = useState(false);
  const [body, setBody] = useState(comment.body);
  const mine = comment.author.membership_id === company.membership_id;
  const tz = company.company.timezone;
  return (
    <li className="py-2.5">
      <p className="text-xs text-ink-2">
        <span className="font-medium text-ink">{personName(comment.author, t("maintenance.unknownPerson"))}</span>
        {" · "}{fmt.dateTime(comment.created_at, tz)}
        {comment.updated_at !== comment.created_at && ` · ${t("workOrders.edited")}`}
      </p>
      {editing ? (
        <form className="mt-1 space-y-2" onSubmit={(e) => {
          e.preventDefault();
          if (!body.trim()) return;
          save.mutate({ commentId: comment.id, body: body.trim() }, { onSuccess: () => setEditing(false) });
        }}>
          <TextArea label={t("workOrders.editComment")} value={body} maxLength={10000} autoFocus onChange={(e) => setBody(e.target.value)} />
          <div className="flex gap-2">
            <Button type="submit" disabled={!body.trim() || save.isPending}>{t("common.save")}</Button>
            <Button variant="ghost" onClick={() => { setEditing(false); setBody(comment.body); }}>{t("common.cancel")}</Button>
          </div>
          {save.error && <Alert>{errorMessage(save.error)}</Alert>}
        </form>
      ) : (
        <>
          <p className="mt-0.5 whitespace-pre-line text-sm">{comment.body}</p>
          {mine && <button type="button" className="mt-1 text-xs text-ink-2 hover:underline" onClick={() => setEditing(true)}>{t("common.edit")}</button>}
        </>
      )}
    </li>
  );
}

function Comments({ workOrder }: { workOrder: WorkOrderDetail }) {
  const { t } = useTranslation();
  const company = useCompany();
  const comments = useComments(workOrder.id);
  const save = useSaveComment(workOrder.id);
  const [body, setBody] = useState("");
  const rights = workOrderRights(workOrder, company);
  return (
    <Card title={t("workOrders.comments")}>
      {comments.isPending && <Spinner label={t("common.loading")} />}
      {comments.error && <Alert>{errorMessage(comments.error)}</Alert>}
      {comments.data?.length === 0 && <p className="text-sm text-ink-2">{t("workOrders.noComments")}</p>}
      {comments.data && comments.data.length > 0 && (
        <ul className="divide-y divide-line">
          {comments.data.map((c) => <CommentItem key={c.id} workOrder={workOrder} comment={c} />)}
        </ul>
      )}
      {rights.comment && (
        <form className="mt-3 space-y-2 border-t border-line pt-3" onSubmit={(e) => {
          e.preventDefault();
          if (!body.trim()) return;
          save.mutate({ body: body.trim() }, { onSuccess: () => setBody("") });
        }}>
          <TextArea label={t("workOrders.addComment")} value={body} maxLength={10000} onChange={(e) => setBody(e.target.value)} />
          <div className="flex justify-end">
            <Button type="submit" disabled={!body.trim() || save.isPending}>{t("workOrders.post")}</Button>
          </div>
          {save.error && <Alert>{errorMessage(save.error)}</Alert>}
        </form>
      )}
    </Card>
  );
}

export function WorkOrderDetailPage() {
  const { t } = useTranslation();
  const { workOrderId = "" } = useParams();
  const company = useCompany();
  const wo = useWorkOrder(workOrderId);
  const toast = useToast();
  const start = useTransition(workOrderId);
  const [target, setTarget] = useState<DialogTarget | null>(null);

  const back = (
    <Link to=".." relative="path" className="text-sm text-ink-2 hover:text-ink hover:underline">← {t("workOrders.back")}</Link>
  );
  if (wo.isPending) return <Spinner label={t("common.loading")} />;
  if (wo.error) return <div className="space-y-3">{back}<Alert>{errorMessage(wo.error)}</Alert></div>;
  const w = wo.data;
  const rights = workOrderRights(w, company);
  const tz = company.company.timezone;
  const cancelNote = w.status === "cancelled"
    ? [...w.status_history].reverse().find((h) => h.to_status === "cancelled")?.note : null;

  return (
    <div className="space-y-4">
      <PageHeader back={back}
        title={<><span className="font-mono">{w.reference}</span> · {w.title}</>}
        subtitle={<span className="inline-flex flex-wrap items-center gap-3">
          <WorkOrderStatusBadge status={w.status} />
          <PriorityBadge priority={w.priority} />
          <WorkTypeLabel type={w.work_type} />
          {w.is_overdue && <OverdueBadge />}
        </span>}
        actions={<>
          {rights.transitions.filter((s) => s !== "cancelled").map((s) => (
            <Button key={s} variant={s === "on_hold" ? "secondary" : "primary"} disabled={start.isPending}
              onClick={() => s === "in_progress"
                // Starting / resuming needs no input: done at once (the history records who and when).
                ? start.mutate({ status: s }, { onSuccess: () => toast(t("workOrders.done.in_progress", { reference: w.reference })) })
                : setTarget(s)}>
              {s === "in_progress" && w.status === "on_hold" ? t("workOrders.actions.resume") : t(ACTION_LABEL[s])}
            </Button>
          ))}
          {rights.edit && (
            <Link to="edit" className="rounded-md border border-line bg-surface px-3.5 py-2 text-sm font-medium hover:bg-surface-2">
              {t("common.edit")}
            </Link>
          )}
          {rights.transitions.includes("cancelled") && (
            <Button variant="ghost" onClick={() => setTarget("cancelled")}>{t("workOrders.actions.cancel")}</Button>
          )}
        </>} />

      {start.error && <Alert>{errorMessage(start.error)}</Alert>}
      {rights.open && !rights.worker && company.can("work_order.execute") && (
        <Alert tone="info">{t("workOrders.notAssignedInfo")}</Alert>
      )}
      {w.status === "completed" && (
        <Alert tone="info">
          {t("workOrders.completedBanner", { date: w.completed_at ? fmt.dateTime(w.completed_at, tz) : "—" })}
          {w.completion_summary && <span className="mt-1 block whitespace-pre-line">{w.completion_summary}</span>}
        </Alert>
      )}
      {w.status === "cancelled" && (
        <Alert>{t("workOrders.cancelledBanner", { reason: cancelNote ?? "—" })}</Alert>
      )}

      <div className="grid gap-4 lg:grid-cols-[2fr_1fr]">
        <div className="space-y-4">
          <Card>
            <dl className="grid gap-4 sm:grid-cols-2">
              <Detail label={t("maintenance.fields.equipment")}>
                {company.can("equipment.view") ? (
                  <Link to={`../../equipment/${w.equipment.id}`} relative="path" className="text-accent hover:underline">
                    <span className="font-mono">{w.equipment.asset_code}</span> · {w.equipment.name}
                  </Link>
                ) : <><span className="font-mono">{w.equipment.asset_code}</span> · {w.equipment.name}</>}
                {w.equipment.archived && <span className="ml-2"><ArchivedBadge /></span>}
              </Detail>
              <Detail label={t("maintenance.fields.dueDate")}>
                {w.due_at ? <span className={w.is_overdue ? "font-medium text-critical" : ""}>{isEndOfDay(w.due_at, tz) ? fmt.date(dueDay(w.due_at, tz)) : fmt.dateTime(w.due_at, tz)}</span> : "—"}
              </Detail>
              {w.request_id && (
                <Detail label={t("workOrders.origin")}>
                  {company.can("maintenance_request.view")
                    ? <Link to={`../../requests/${w.request_id}`} relative="path" className="text-accent hover:underline">{t("workOrders.fromRequestLink")}</Link>
                    : t("workOrders.fromRequestLink")}
                </Detail>
              )}
              {w.plan_id && (
                <Detail label={t("workOrders.origin")}>
                  {company.can("maintenance_plan.view")
                    ? <Link to={`../../plans/${w.plan_id}`} relative="path" className="text-accent hover:underline">{t("workOrders.fromPlanLink")}</Link>
                    : t("workOrders.fromPlanLink")}
                  {w.plan_due_date && ` · ${fmt.date(w.plan_due_date)}`}
                </Detail>
              )}
              <Detail label={t("workOrders.createdBy")}>
                {personName(w.created_by, t("maintenance.system"))} · {fmt.dateTime(w.created_at, tz)}
              </Detail>
              {w.started_at && <Detail label={t("workOrders.startedAt")}>{fmt.dateTime(w.started_at, tz)}</Detail>}
            </dl>
            {w.description && (
              <div className="mt-4 border-t border-line pt-3">
                <p className="mb-1 text-xs text-ink-2">{t("maintenance.fields.description")}</p>
                <p className="whitespace-pre-line text-sm">{w.description}</p>
              </div>
            )}
          </Card>
          <Checklist workOrder={w} />
          <Interventions workOrder={w} />
          <Comments workOrder={w} />
        </div>
        <div className="space-y-4">
          <Assignees workOrder={w} />
          <Timeline entries={w.status_history} label={(s) => t(`maintenance.woStatuses.${s}`, { defaultValue: s })} />
        </div>
      </div>

      {target && <TransitionDialog workOrder={w} target={target} onClose={() => setTarget(null)} />}
    </div>
  );
}
