import { useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { Link, useNavigate, useParams } from "react-router";

import { ApiError } from "../api/client";
import {
  CRITICALITIES,
  EQUIPMENT_STATUSES,
  type Equipment,
  type EquipmentInput,
  type GroupSummary,
} from "../api/types";
import { useCompany } from "../company/CompanyContext";
import { todayIn } from "../dashboard/period";
import { Alert, Button, Card, Field, PageHeader, SelectField, Spinner, TextArea, useToast } from "../components/ui";
import { errorMessage } from "../i18n";
import { useEquipment, useGroups, useSaveEquipment, type GroupKind } from "./api";

const CODE = /^[A-Za-z0-9][A-Za-z0-9._/-]*$/;

type FormState = Record<keyof EquipmentInput, string>;
type Errors = Partial<Record<keyof EquipmentInput, string>>;

const OPTIONAL = ["department_id", "category_id", "manufacturer", "model", "serial_number", "location",
  "description", "installation_date"] as const;

function toForm(e?: Equipment): FormState {
  return {
    asset_code: e?.asset_code ?? "",
    name: e?.name ?? "",
    department_id: e?.department?.id ?? "",
    category_id: e?.category?.id ?? "",
    manufacturer: e?.manufacturer ?? "",
    model: e?.model ?? "",
    serial_number: e?.serial_number ?? "",
    location: e?.location ?? "",
    description: e?.description ?? "",
    criticality: e?.criticality ?? "medium",
    status: e?.status ?? "operational",
    installation_date: e?.installation_date ?? "",
  };
}

/** Form values -> API body; empty optional fields become null (cleared). */
function toInput(form: FormState): EquipmentInput {
  const input = { ...form } as Record<string, string | null>;
  for (const key of OPTIONAL) input[key] = form[key].trim() || null;
  input.asset_code = form.asset_code.trim();
  input.name = form.name.trim();
  return input as unknown as EquipmentInput;
}

/** Only the fields that changed, so an edit never re-sends (or re-validates) the rest. */
function changes(before: EquipmentInput, after: EquipmentInput): Partial<EquipmentInput> {
  const diff: Partial<Record<keyof EquipmentInput, unknown>> = {};
  for (const key of Object.keys(after) as (keyof EquipmentInput)[]) {
    if (after[key] !== before[key]) diff[key] = after[key];
  }
  return diff as Partial<EquipmentInput>;
}

function GroupSelect({ kind, label, value, current, onChange, error }: {
  kind: GroupKind;
  label: string;
  value: string;
  current: GroupSummary | null | undefined;
  onChange: (value: string) => void;
  error?: string;
}) {
  const { t } = useTranslation();
  const groups = useGroups(kind);
  const options = groups.data ?? [];
  // Keep showing an archived group the equipment still belongs to.
  const stale = current && !options.some((g) => g.id === current.id) ? current : null;
  return (
    <SelectField label={label} value={value} onChange={(e) => onChange(e.target.value)} error={error}
      disabled={groups.isPending}>
      <option value="">{t("equipment.none")}</option>
      {stale && <option value={stale.id}>{t("equipment.groupArchived", { name: stale.name })}</option>}
      {options.map((g) => <option key={g.id} value={g.id}>{g.name}</option>)}
    </SelectField>
  );
}

function EquipmentForm({ equipment }: { equipment?: Equipment }) {
  const { t } = useTranslation();
  const { company } = useCompany();
  const navigate = useNavigate();
  const toast = useToast();
  const save = useSaveEquipment(equipment?.id);
  const [form, setForm] = useState<FormState>(() => toForm(equipment));
  const [errors, setErrors] = useState<Errors>({});
  const today = todayIn(company.timezone);

  const set = (key: keyof EquipmentInput) => (value: string) => {
    setForm((f) => ({ ...f, [key]: value }));
    setErrors((e) => ({ ...e, [key]: undefined }));
  };

  function validate(): Errors {
    const found: Errors = {};
    if (!form.asset_code.trim()) found.asset_code = t("equipment.form.required");
    else if (!CODE.test(form.asset_code.trim())) found.asset_code = t("equipment.form.invalidCode");
    if (!form.name.trim()) found.name = t("equipment.form.required");
    if (form.installation_date && form.installation_date > today) found.installation_date = t("equipment.form.futureDate");
    return found;
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    const found = validate();
    setErrors(found);
    if (Object.keys(found).length) return;
    const input = toInput(form);
    const body = equipment ? changes(toInput(toForm(equipment)), input) : input;
    if (equipment && Object.keys(body).length === 0) {
      toast(t("equipment.form.unchanged"));
      return;
    }
    try {
      const saved = await save.mutateAsync(body);
      toast(equipment ? t("equipment.form.updated") : t("equipment.form.created", { code: saved.asset_code }));
      navigate(equipment ? ".." : `../${saved.id}`, { relative: "path", replace: !equipment });
    } catch (err) {
      // Field-level API conflicts go next to their field.
      if (err instanceof ApiError && err.code === "asset_code_taken") setErrors({ asset_code: errorMessage(err) });
      else if (err instanceof ApiError && err.code === "invalid_department") setErrors({ department_id: errorMessage(err) });
      else if (err instanceof ApiError && err.code === "invalid_category") setErrors({ category_id: errorMessage(err) });
    }
  }

  const fieldError = save.error instanceof ApiError
    && ["asset_code_taken", "invalid_department", "invalid_category"].includes(save.error.code);

  return (
    <form onSubmit={submit} noValidate className="space-y-4">
      {save.error && !fieldError && <Alert>{errorMessage(save.error)}</Alert>}
      <Card title={t("equipment.form.identity")}>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label={t("equipment.fields.asset_code")} hint={t("equipment.hints.asset_code")} required
            maxLength={64} value={form.asset_code} onChange={(e) => set("asset_code")(e.target.value)}
            error={errors.asset_code} autoFocus={!equipment} className="font-mono" />
          <Field label={t("equipment.fields.name")} required maxLength={200} value={form.name}
            onChange={(e) => set("name")(e.target.value)} error={errors.name} />
          <SelectField label={t("equipment.fields.status")} value={form.status}
            onChange={(e) => set("status")(e.target.value)}>
            {EQUIPMENT_STATUSES.map((s) => <option key={s} value={s}>{t(`equipment.statuses.${s}`)}</option>)}
          </SelectField>
          <SelectField label={t("equipment.fields.criticality")} value={form.criticality}
            onChange={(e) => set("criticality")(e.target.value)}>
            {CRITICALITIES.map((c) => <option key={c} value={c}>{t(`equipment.criticalities.${c}`)}</option>)}
          </SelectField>
        </div>
      </Card>
      <Card title={t("equipment.form.classification")}>
        <div className="grid gap-4 sm:grid-cols-2">
          <GroupSelect kind="departments" label={t("equipment.fields.department_id")} value={form.department_id}
            current={equipment?.department} onChange={set("department_id")} error={errors.department_id} />
          <GroupSelect kind="equipment-categories" label={t("equipment.fields.category_id")} value={form.category_id}
            current={equipment?.category} onChange={set("category_id")} error={errors.category_id} />
          <Field label={t("equipment.fields.location")} maxLength={200} value={form.location}
            onChange={(e) => set("location")(e.target.value)} />
          <Field label={t("equipment.fields.installation_date")} type="date" max={today}
            value={form.installation_date} onChange={(e) => set("installation_date")(e.target.value)}
            error={errors.installation_date} hint={t("equipment.hints.installation_date")} />
        </div>
      </Card>
      <Card title={t("equipment.form.technical")}>
        <div className="grid gap-4 sm:grid-cols-3">
          <Field label={t("equipment.fields.manufacturer")} maxLength={150} value={form.manufacturer}
            onChange={(e) => set("manufacturer")(e.target.value)} />
          <Field label={t("equipment.fields.model")} maxLength={150} value={form.model}
            onChange={(e) => set("model")(e.target.value)} />
          <Field label={t("equipment.fields.serial_number")} maxLength={150} value={form.serial_number}
            onChange={(e) => set("serial_number")(e.target.value)} />
        </div>
        <div className="mt-4">
          <TextArea label={t("equipment.fields.description")} maxLength={5000} value={form.description}
            onChange={(e) => set("description")(e.target.value)} />
        </div>
      </Card>
      <div className="flex flex-wrap justify-end gap-2">
        <Link to=".." relative="path" className="rounded-md border border-line px-3.5 py-2 text-sm font-medium hover:bg-surface-2">
          {t("common.cancel")}
        </Link>
        <Button type="submit" disabled={save.isPending}>
          {save.isPending ? t("common.saving") : equipment ? t("common.save") : t("equipment.form.create")}
        </Button>
      </div>
    </form>
  );
}

export function EquipmentCreatePage() {
  const { t } = useTranslation();
  return (
    <div className="mx-auto max-w-4xl space-y-4">
      <PageHeader title={t("equipment.form.createTitle")} />
      <EquipmentForm />
    </div>
  );
}

export function EquipmentEditPage() {
  const { t } = useTranslation();
  const { equipmentId = "" } = useParams();
  const equipment = useEquipment(equipmentId);
  return (
    <div className="mx-auto max-w-4xl space-y-4">
      {equipment.data && <PageHeader title={t("equipment.form.editTitle", { code: equipment.data.asset_code })} />}
      {equipment.isPending && <Spinner label={t("common.loading")} />}
      {equipment.error && <Alert>{errorMessage(equipment.error)}</Alert>}
      {equipment.data?.archived_at && <Alert tone="info">{t("equipment.form.archivedReadOnly")}</Alert>}
      {equipment.data && !equipment.data.archived_at && <EquipmentForm key={equipment.data.updated_at} equipment={equipment.data} />}
    </div>
  );
}
