import { useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { Link, useNavigate, useParams, useSearchParams } from "react-router";

import { ApiError } from "../api/client";
import { PRIORITIES, WORK_TYPES, type Priority, type WorkOrderDetail, type WorkOrderInput, type WorkType } from "../api/types";
import { useCompany } from "../company/CompanyContext";
import { Alert, Button, Card, Field, PageHeader, SelectField, Spinner, TextArea, useToast } from "../components/ui";
import { errorMessage } from "../i18n";
import { useRequest, useSaveWorkOrder, useWorkOrder } from "./api";
import { AssigneePicker, ChecklistEditor, EquipmentPicker } from "./components";
import { workOrderRights } from "./rules";
import { dueDay, endOfDayIso } from "./time";

interface FormState {
  equipment_id: string;
  title: string;
  description: string;
  work_type: WorkType;
  priority: Priority;
  due: string;
  assignees: string[];
  tasks: string[];
}
type Errors = Partial<Record<"equipment_id" | "title" | "due", string>>;

const FIELD_CODES: Record<string, keyof Errors> = {
  invalid_equipment: "equipment_id",
  equipment_not_found: "equipment_id",
  equipment_archived: "equipment_id",
  equipment_mismatch: "equipment_id",
};

function WorkOrderForm({ workOrder }: { workOrder?: WorkOrderDetail }) {
  const { t } = useTranslation();
  const { can, company } = useCompany();
  const navigate = useNavigate();
  const toast = useToast();
  const [params] = useSearchParams();
  const requestId = workOrder ? null : params.get("request_id");
  // Showing the request needs maintenance_request.view; creating from it does not.
  const request = useRequest(requestId ?? "", !!requestId && can("maintenance_request.view"));
  const save = useSaveWorkOrder(workOrder?.id);
  const tz = company.timezone;
  const initialDue = workOrder?.due_at ? dueDay(workOrder.due_at, tz) : "";
  const [form, setForm] = useState<FormState>(() => ({
    equipment_id: workOrder?.equipment.id ?? params.get("equipment_id") ?? "",
    title: workOrder?.title ?? "",
    description: workOrder?.description ?? "",
    work_type: workOrder?.work_type ?? "corrective",
    priority: workOrder?.priority ?? "medium",
    due: initialDue,
    assignees: [],
    tasks: [],
  }));
  const [errors, setErrors] = useState<Errors>({});

  const set = <K extends keyof FormState>(key: K) => (value: FormState[K]) => {
    setForm((f) => ({ ...f, [key]: value }));
    if (key in errors) setErrors((e) => ({ ...e, [key]: undefined }));
  };

  async function submit(event: FormEvent) {
    event.preventDefault();
    const found: Errors = {};
    if (!workOrder && !requestId && !form.equipment_id) found.equipment_id = t("maintenance.form.required");
    if (!form.title.trim()) found.title = t("maintenance.form.required");
    setErrors(found);
    if (Object.keys(found).length) return;
    const due = form.due ? endOfDayIso(form.due, tz) : null;
    let body: Partial<WorkOrderInput>;
    if (workOrder) {
      body = {};
      if (form.title.trim() !== workOrder.title) body.title = form.title.trim();
      if ((form.description.trim() || null) !== workOrder.description) body.description = form.description.trim() || null;
      if (form.priority !== workOrder.priority) body.priority = form.priority;
      if (form.due !== initialDue) body.due_at = due;
      if (Object.keys(body).length === 0) {
        toast(t("maintenance.form.unchanged"));
        return;
      }
    } else {
      body = {
        ...(requestId ? { request_id: requestId } : { equipment_id: form.equipment_id }),
        title: form.title.trim(),
        description: form.description.trim() || null,
        work_type: form.work_type,
        priority: form.priority,
        due_at: due,
        ...(form.assignees.length && { assignee_membership_ids: form.assignees }),
        ...(form.tasks.length && { tasks: form.tasks.map((description) => ({ description })) }),
      };
    }
    try {
      const saved = await save.mutateAsync(body);
      toast(workOrder ? t("workOrders.updated") : t("workOrders.created", { reference: saved.reference }));
      navigate(workOrder ? ".." : `../${saved.id}`, { relative: "path", replace: !workOrder });
    } catch (err) {
      const field = err instanceof ApiError ? FIELD_CODES[err.code] : undefined;
      if (field) setErrors({ [field]: errorMessage(err) });
    }
  }

  const fieldError = save.error instanceof ApiError && save.error.code in FIELD_CODES;

  return (
    <form onSubmit={submit} noValidate className="space-y-4">
      {save.error && !fieldError && <Alert>{errorMessage(save.error)}</Alert>}
      <Card>
        <div className="space-y-4">
          {workOrder ? (
            <p className="text-sm">
              <span className="text-ink-2">{t("maintenance.fields.equipment")} : </span>
              <span className="font-mono">{workOrder.equipment.asset_code}</span> · {workOrder.equipment.name}
            </p>
          ) : requestId ? (
            <div className="rounded-md bg-surface-2 px-3 py-2 text-sm">
              {!can("maintenance_request.view") && t("workOrders.fromRequestHidden")}
              {request.isLoading && t("common.loading")}
              {request.error && <span className="text-critical">{errorMessage(request.error)}</span>}
              {request.data && t("workOrders.fromRequest", {
                reference: request.data.reference, equipment: `${request.data.equipment.asset_code} · ${request.data.equipment.name}`,
              })}
              {errors.equipment_id && <p className="text-xs text-critical">{errors.equipment_id}</p>}
            </div>
          ) : (
            <EquipmentPicker value={form.equipment_id} required onChange={set("equipment_id")} error={errors.equipment_id} />
          )}
          <Field label={t("maintenance.fields.title")} required maxLength={200} value={form.title} error={errors.title}
            onChange={(e) => set("title")(e.target.value)} autoFocus={!workOrder} />
          <TextArea label={t("maintenance.fields.description")} maxLength={10000} value={form.description}
            onChange={(e) => set("description")(e.target.value)} />
          <div className="grid gap-4 sm:grid-cols-3">
            {!workOrder && (
              <SelectField label={t("maintenance.fields.workType")} value={form.work_type}
                onChange={(e) => set("work_type")(e.target.value as WorkType)}>
                {WORK_TYPES.map((w) => <option key={w} value={w}>{t(`maintenance.workTypes.${w}`)}</option>)}
              </SelectField>
            )}
            <SelectField label={t("maintenance.priority")} value={form.priority}
              onChange={(e) => set("priority")(e.target.value as Priority)}>
              {PRIORITIES.map((p) => <option key={p} value={p}>{t(`maintenance.priorities.${p}`)}</option>)}
            </SelectField>
            <Field label={t("maintenance.fields.dueDate")} type="date" value={form.due}
              onChange={(e) => set("due")(e.target.value)} hint={t("maintenance.dueHint", { tz })} />
          </div>
        </div>
      </Card>
      {!workOrder && (
        <Card>
          <div className="space-y-4">
            {can("work_order.assign")
              ? <AssigneePicker value={form.assignees} onChange={set("assignees")} />
              : <p className="text-sm text-ink-2">{t("workOrders.assignLater")}</p>}
            <ChecklistEditor label={t("maintenance.fields.checklist")} value={form.tasks} onChange={set("tasks")} />
          </div>
        </Card>
      )}
      <div className="flex flex-wrap justify-end gap-2">
        <Link to=".." relative="path" className="rounded-md border border-line px-3.5 py-2 text-sm font-medium hover:bg-surface-2">
          {t("common.cancel")}
        </Link>
        <Button type="submit" disabled={save.isPending}>
          {save.isPending ? t("common.saving") : workOrder ? t("common.save") : t("workOrders.create")}
        </Button>
      </div>
    </form>
  );
}

export function WorkOrderCreatePage() {
  const { t } = useTranslation();
  return (
    <div className="mx-auto max-w-3xl space-y-4">
      <PageHeader title={t("workOrders.createTitle")} />
      <WorkOrderForm />
    </div>
  );
}

export function WorkOrderEditPage() {
  const { t } = useTranslation();
  const { workOrderId = "" } = useParams();
  const company = useCompany();
  const wo = useWorkOrder(workOrderId);
  const rights = wo.data ? workOrderRights(wo.data, company) : null;
  return (
    <div className="mx-auto max-w-3xl space-y-4">
      {wo.data && <PageHeader title={t("workOrders.editTitle", { reference: wo.data.reference })} />}
      {wo.isPending && <Spinner label={t("common.loading")} />}
      {wo.error && <Alert>{errorMessage(wo.error)}</Alert>}
      {rights && !rights.edit && <Alert tone="info">{t("workOrders.notEditable")}</Alert>}
      {wo.data && rights?.edit && <WorkOrderForm key={wo.data.updated_at} workOrder={wo.data} />}
    </div>
  );
}
