import { useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { Link, useNavigate, useParams, useSearchParams } from "react-router";

import { ApiError } from "../api/client";
import { PRIORITIES, type MaintenanceRequestDetail, type Priority, type RequestInput } from "../api/types";
import { useCompany } from "../company/CompanyContext";
import { Alert, Button, Card, Field, PageHeader, SelectField, Spinner, TextArea, useToast } from "../components/ui";
import { errorMessage } from "../i18n";
import { useRequest, useSaveRequest } from "./api";
import { EquipmentPicker } from "./components";
import { requestRights } from "./rules";

type Errors = Partial<Record<keyof RequestInput, string>>;

const FIELD_CODES: Record<string, keyof RequestInput> = {
  invalid_equipment: "equipment_id",
  equipment_not_found: "equipment_id",
  equipment_archived: "equipment_id",
};

function RequestForm({ request }: { request?: MaintenanceRequestDetail }) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const toast = useToast();
  const [params] = useSearchParams();
  const save = useSaveRequest(request?.id);
  const [form, setForm] = useState<RequestInput>(() => ({
    equipment_id: request?.equipment.id ?? params.get("equipment_id") ?? "",
    title: request?.title ?? "",
    description: request?.description ?? "",
    priority: request?.priority ?? "medium",
  }));
  const [errors, setErrors] = useState<Errors>({});
  // The equipment can only change while the request is still submitted (API rule).
  const equipmentLocked = !!request && request.status !== "submitted";

  const set = <K extends keyof RequestInput>(key: K) => (value: RequestInput[K]) => {
    setForm((f) => ({ ...f, [key]: value }));
    setErrors((e) => ({ ...e, [key]: undefined }));
  };

  async function submit(event: FormEvent) {
    event.preventDefault();
    const found: Errors = {};
    if (!form.equipment_id) found.equipment_id = t("maintenance.form.required");
    if (!form.title.trim()) found.title = t("maintenance.form.required");
    if (!form.description.trim()) found.description = t("maintenance.form.required");
    setErrors(found);
    if (Object.keys(found).length) return;
    const input: RequestInput = { ...form, title: form.title.trim(), description: form.description.trim() };
    let body: Partial<RequestInput> = input;
    if (request) {
      body = {};
      if (!equipmentLocked && input.equipment_id !== request.equipment.id) body.equipment_id = input.equipment_id;
      if (input.title !== request.title) body.title = input.title;
      if (input.description !== request.description) body.description = input.description;
      if (input.priority !== request.priority) body.priority = input.priority;
      if (Object.keys(body).length === 0) {
        toast(t("maintenance.form.unchanged"));
        return;
      }
    }
    try {
      const saved = await save.mutateAsync(body);
      toast(request ? t("requests.updated") : t("requests.created", { reference: saved.reference }));
      navigate(request ? ".." : `../${saved.id}`, { relative: "path", replace: !request });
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
          <EquipmentPicker value={form.equipment_id} initial={request?.equipment} required disabled={equipmentLocked}
            onChange={set("equipment_id")} error={errors.equipment_id} />
          {equipmentLocked && <p className="text-xs text-ink-2">{t("requests.equipmentLocked")}</p>}
          <div className="grid gap-4 sm:grid-cols-[2fr_1fr]">
            <Field label={t("maintenance.fields.title")} required maxLength={200} value={form.title}
              onChange={(e) => set("title")(e.target.value)} error={errors.title}
              placeholder={t("requests.titlePlaceholder")} autoFocus={!request} />
            <SelectField label={t("maintenance.priority")} value={form.priority}
              onChange={(e) => set("priority")(e.target.value as Priority)}>
              {PRIORITIES.map((p) => <option key={p} value={p}>{t(`maintenance.priorities.${p}`)}</option>)}
            </SelectField>
          </div>
          <TextArea label={t("requests.description")} required maxLength={10000} value={form.description}
            onChange={(e) => set("description")(e.target.value)} error={errors.description}
            hint={t("requests.descriptionHint")} />
        </div>
      </Card>
      {!request && <p className="text-sm text-ink-2">{t("requests.attachLater")}</p>}
      <div className="flex flex-wrap justify-end gap-2">
        <Link to=".." relative="path" className="rounded-md border border-line px-3.5 py-2 text-sm font-medium hover:bg-surface-2">
          {t("common.cancel")}
        </Link>
        <Button type="submit" disabled={save.isPending}>
          {save.isPending ? t("common.saving") : request ? t("common.save") : t("requests.submit")}
        </Button>
      </div>
    </form>
  );
}

export function RequestCreatePage() {
  const { t } = useTranslation();
  return (
    <div className="mx-auto max-w-3xl space-y-4">
      <PageHeader title={t("requests.createTitle")} subtitle={t("requests.createSubtitle")} />
      <RequestForm />
    </div>
  );
}

export function RequestEditPage() {
  const { t } = useTranslation();
  const { requestId = "" } = useParams();
  const company = useCompany();
  const request = useRequest(requestId);
  const rights = request.data ? requestRights(request.data, company) : null;
  return (
    <div className="mx-auto max-w-3xl space-y-4">
      {request.data && <PageHeader title={t("requests.editTitle", { reference: request.data.reference })} />}
      {request.isPending && <Spinner label={t("common.loading")} />}
      {request.error && <Alert>{errorMessage(request.error)}</Alert>}
      {rights && !rights.edit && <Alert tone="info">{t("requests.notEditable")}</Alert>}
      {request.data && rights?.edit && <RequestForm key={request.data.updated_at} request={request.data} />}
    </div>
  );
}
