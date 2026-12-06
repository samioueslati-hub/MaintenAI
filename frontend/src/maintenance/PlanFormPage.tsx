import { useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { Link, useNavigate, useParams, useSearchParams } from "react-router";

import { ApiError } from "../api/client";
import { PLAN_FREQUENCIES, type MaintenancePlan, type PlanFrequency, type PlanInput } from "../api/types";
import { useCompany } from "../company/CompanyContext";
import { Alert, Button, Card, Field, PageHeader, SelectField, Spinner, TextArea, useToast } from "../components/ui";
import { todayIn } from "../dashboard/period";
import { errorMessage } from "../i18n";
import { usePlan, useSavePlan } from "./api";
import { AssigneePicker, ChecklistEditor, EquipmentPicker } from "./components";
import { frequencyLabel } from "./plan-format";

interface FormState {
  equipment_id: string;
  name: string;
  description: string;
  frequency: PlanFrequency;
  interval_value: string;
  start_date: string;
  next_due_date: string;
  technician: string[];
  tasks: string[];
}
type Errors = Partial<Record<keyof FormState, string>>;

const FIELD_CODES: Record<string, keyof FormState> = {
  invalid_equipment: "equipment_id",
  equipment_not_found: "equipment_id",
  equipment_archived: "equipment_id",
  not_a_plan_occurrence: "next_due_date",
  invalid_assignee: "technician",
};

const DATE = /^\d{4}-\d{2}-\d{2}$/;

function PlanForm({ plan }: { plan?: MaintenancePlan }) {
  const { t } = useTranslation();
  const { company, can } = useCompany();
  const navigate = useNavigate();
  const toast = useToast();
  const [params] = useSearchParams();
  const save = useSavePlan(plan?.id);
  const [form, setForm] = useState<FormState>(() => ({
    equipment_id: plan?.equipment.id ?? params.get("equipment_id") ?? "",
    name: plan?.name ?? "",
    description: plan?.description ?? "",
    frequency: plan?.frequency ?? "monthly",
    interval_value: String(plan?.interval_value ?? 1),
    start_date: plan?.start_date ?? todayIn(company.timezone),
    next_due_date: plan?.next_due_date ?? "",
    technician: plan?.assigned_to ? [plan.assigned_to.membership_id] : [],
    tasks: [],
  }));
  const [errors, setErrors] = useState<Errors>({});

  const set = <K extends keyof FormState>(key: K) => (value: FormState[K]) => {
    setForm((f) => ({ ...f, [key]: value }));
    setErrors((e) => ({ ...e, [key]: undefined }));
  };

  const interval = Number(form.interval_value);
  const intervalOk = /^\d+$/.test(form.interval_value.trim()) && interval >= 1 && interval <= 366;

  async function submit(event: FormEvent) {
    event.preventDefault();
    const found: Errors = {};
    if (!plan && !form.equipment_id) found.equipment_id = t("maintenance.form.required");
    if (!form.name.trim()) found.name = t("maintenance.form.required");
    if (!intervalOk) found.interval_value = t("plans.invalidInterval");
    if (!DATE.test(form.start_date)) found.start_date = t("maintenance.form.required");
    if (form.next_due_date && form.next_due_date < form.start_date) found.next_due_date = t("plans.beforeStart");
    setErrors(found);
    if (Object.keys(found).length) return;
    const technician = form.technician[0] ?? null;
    let body: Partial<PlanInput>;
    if (plan) {
      body = {};
      if ((form.description.trim() || null) !== plan.description) body.description = form.description.trim() || null;
      if (form.frequency !== plan.frequency) body.frequency = form.frequency;
      if (interval !== plan.interval_value) body.interval_value = interval;
      if (form.start_date !== plan.start_date) body.start_date = form.start_date;
      if (form.next_due_date && form.next_due_date !== plan.next_due_date) body.next_due_date = form.next_due_date;
      if (can("user.view") && technician !== (plan.assigned_to?.membership_id ?? null)) body.assigned_membership_id = technician;
      if (form.name.trim() === plan.name && Object.keys(body).length === 0) {
        toast(t("maintenance.form.unchanged"));
        return;
      }
      // The API needs one of name / schedule in every edit: the name is always sent.
      body.name = form.name.trim();
    } else {
      body = {
        equipment_id: form.equipment_id,
        name: form.name.trim(),
        description: form.description.trim() || null,
        frequency: form.frequency,
        interval_value: interval,
        start_date: form.start_date,
        next_due_date: form.next_due_date || null,
        assigned_membership_id: technician,
        ...(form.tasks.length && { tasks: form.tasks.map((description) => ({ description })) }),
      };
    }
    try {
      const saved = await save.mutateAsync(body);
      toast(plan ? t("plans.updated") : t("plans.created", { name: saved.name }));
      navigate(plan ? ".." : `../${saved.id}`, { relative: "path", replace: !plan });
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
          {plan ? (
            <p className="text-sm">
              <span className="text-ink-2">{t("maintenance.fields.equipment")} : </span>
              <span className="font-mono">{plan.equipment.asset_code}</span> · {plan.equipment.name}
            </p>
          ) : (
            <EquipmentPicker value={form.equipment_id} required onChange={set("equipment_id")} error={errors.equipment_id} />
          )}
          <Field label={t("plans.fields.name")} required maxLength={200} value={form.name} error={errors.name}
            placeholder={t("plans.namePlaceholder")} onChange={(e) => set("name")(e.target.value)} autoFocus={!plan} />
          <TextArea label={t("maintenance.fields.description")} maxLength={10000} value={form.description}
            onChange={(e) => set("description")(e.target.value)} />
        </div>
      </Card>
      <Card title={t("plans.schedule")}>
        <div className="grid gap-4 sm:grid-cols-2">
          <SelectField label={t("plans.fields.frequency")} value={form.frequency}
            onChange={(e) => set("frequency")(e.target.value as PlanFrequency)}>
            {PLAN_FREQUENCIES.map((f) => <option key={f} value={f}>{t(`plans.frequencies.${f}`)}</option>)}
          </SelectField>
          <Field label={t("plans.fields.interval")} inputMode="numeric" required value={form.interval_value}
            error={errors.interval_value} className="tabular" onChange={(e) => set("interval_value")(e.target.value)}
            hint={intervalOk ? frequencyLabel(t, { frequency: form.frequency, interval_value: interval }) : undefined} />
          <Field label={t("plans.fields.startDate")} type="date" required value={form.start_date} error={errors.start_date}
            onChange={(e) => set("start_date")(e.target.value)} hint={t("plans.startHint")} />
          <Field label={t("plans.fields.nextDue")} type="date" value={form.next_due_date} error={errors.next_due_date}
            onChange={(e) => set("next_due_date")(e.target.value)}
            hint={plan ? t("plans.nextDueEditHint") : t("plans.nextDueHint", { tz: company.timezone })} />
        </div>
      </Card>
      <Card>
        <div className="space-y-4">
          <AssigneePicker single value={form.technician} onChange={set("technician")} legend={t("plans.fields.technician")} />
          {errors.technician && <p className="text-xs text-critical">{errors.technician}</p>}
          {!plan && <ChecklistEditor label={t("maintenance.fields.checklist")} value={form.tasks} onChange={set("tasks")} />}
          {plan && <p className="text-sm text-ink-2">{t("plans.checklistOnDetail")}</p>}
        </div>
      </Card>
      <div className="flex flex-wrap justify-end gap-2">
        <Link to=".." relative="path" className="rounded-md border border-line px-3.5 py-2 text-sm font-medium hover:bg-surface-2">
          {t("common.cancel")}
        </Link>
        <Button type="submit" disabled={save.isPending}>
          {save.isPending ? t("common.saving") : plan ? t("common.save") : t("plans.create")}
        </Button>
      </div>
    </form>
  );
}

export function PlanCreatePage() {
  const { t } = useTranslation();
  return (
    <div className="mx-auto max-w-3xl space-y-4">
      <PageHeader title={t("plans.createTitle")} />
      <PlanForm />
    </div>
  );
}

export function PlanEditPage() {
  const { t } = useTranslation();
  const { planId = "" } = useParams();
  const plan = usePlan(planId);
  return (
    <div className="mx-auto max-w-3xl space-y-4">
      {plan.data && <PageHeader title={t("plans.editTitle", { name: plan.data.name })} />}
      {plan.isPending && <Spinner label={t("common.loading")} />}
      {plan.error && <Alert>{errorMessage(plan.error)}</Alert>}
      {plan.data && <PlanForm key={plan.data.updated_at} plan={plan.data} />}
    </div>
  );
}
