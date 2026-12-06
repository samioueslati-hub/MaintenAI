import { useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { Link, useNavigate, useParams } from "react-router";

import { ApiError } from "../api/client";
import type { SparePart, SparePartInput } from "../api/types";
import { useCompany } from "../company/CompanyContext";
import { Alert, Button, Card, Field, PageHeader, Spinner, TextArea, useToast } from "../components/ui";
import { errorMessage } from "../i18n";
import { usePart, useSavePart } from "./api";
import { moneyInput, parseMoney, parseQuantity } from "./values";

const PART_NUMBER = /^[A-Za-z0-9][A-Za-z0-9._/ -]*$/;

interface FormState {
  part_number: string;
  name: string;
  description: string;
  minimum_stock: string;
  unit_cost: string;
  storage_location: string;
  allow_negative_stock: boolean;
  opening_quantity: string;
}
type Errors = Partial<Record<keyof FormState, string>>;

const FIELD_CODES: Record<string, keyof FormState> = {
  part_number_taken: "part_number",
  negative_stock_present: "allow_negative_stock",
};

function toForm(p?: SparePart): FormState {
  return {
    part_number: p?.part_number ?? "",
    name: p?.name ?? "",
    description: p?.description ?? "",
    minimum_stock: String(p?.minimum_stock ?? 0),
    unit_cost: p ? moneyInput(p.unit_cost) : "0,00",
    storage_location: p?.storage_location ?? "",
    allow_negative_stock: p?.allow_negative_stock ?? false,
    opening_quantity: "0",
  };
}

/** Valid form -> API body (stock itself is never part of it, except the opening quantity on creation). */
function toInput(form: FormState): SparePartInput {
  return {
    part_number: form.part_number.trim(),
    name: form.name.trim(),
    description: form.description.trim() || null,
    minimum_stock: parseQuantity(form.minimum_stock) ?? 0,
    unit_cost: parseMoney(form.unit_cost) ?? "0.00",
    storage_location: form.storage_location.trim() || null,
    allow_negative_stock: form.allow_negative_stock,
  };
}

function changes(before: SparePartInput, after: SparePartInput): Partial<SparePartInput> {
  const diff: Partial<Record<keyof SparePartInput, unknown>> = {};
  for (const key of Object.keys(after) as (keyof SparePartInput)[]) {
    if (after[key] !== before[key]) diff[key] = after[key];
  }
  return diff as Partial<SparePartInput>;
}

function PartForm({ part }: { part?: SparePart }) {
  const { t } = useTranslation();
  const { can } = useCompany();
  const navigate = useNavigate();
  const toast = useToast();
  const save = useSavePart(part?.id);
  const [form, setForm] = useState<FormState>(() => toForm(part));
  const [errors, setErrors] = useState<Errors>({});
  const isAdmin = can("company.manage");
  const canOpen = !part && can("inventory.transact");

  const set = <K extends keyof FormState>(key: K) => (value: FormState[K]) => {
    setForm((f) => ({ ...f, [key]: value }));
    setErrors((e) => ({ ...e, [key]: undefined }));
  };

  function validate(): Errors {
    const found: Errors = {};
    const code = form.part_number.trim();
    if (!code) found.part_number = t("inventory.form.required");
    else if (!PART_NUMBER.test(code)) found.part_number = t("inventory.form.invalidCode");
    if (!form.name.trim()) found.name = t("inventory.form.required");
    if (parseQuantity(form.minimum_stock) === null) found.minimum_stock = t("inventory.form.invalidInteger");
    if (parseMoney(form.unit_cost) === null) found.unit_cost = t("inventory.form.invalidMoney");
    if (canOpen && parseQuantity(form.opening_quantity) === null) found.opening_quantity = t("inventory.form.invalidInteger");
    return found;
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    const found = validate();
    setErrors(found);
    if (Object.keys(found).length) return;
    const input = toInput(form);
    let body: Partial<SparePartInput>;
    if (part) {
      body = changes(toInput(toForm(part)), input);
      if (Object.keys(body).length === 0) {
        toast(t("inventory.form.unchanged"));
        return;
      }
    } else {
      body = { ...input };
      // Administrator-only and stock-moving fields are sent only when the role may set them.
      if (!isAdmin) delete body.allow_negative_stock;
      const opening = parseQuantity(form.opening_quantity) ?? 0;
      if (canOpen && opening > 0) body.opening_quantity = opening;
    }
    try {
      const saved = await save.mutateAsync(body);
      toast(part ? t("inventory.form.updated") : t("inventory.form.created", { code: saved.part_number }));
      navigate(part ? ".." : `../${saved.id}`, { relative: "path", replace: !part });
    } catch (err) {
      const field = err instanceof ApiError ? FIELD_CODES[err.code] : undefined;
      if (field) setErrors({ [field]: errorMessage(err) });
    }
  }

  const fieldError = save.error instanceof ApiError && save.error.code in FIELD_CODES;

  return (
    <form onSubmit={submit} noValidate className="space-y-4">
      {save.error && !fieldError && <Alert>{errorMessage(save.error)}</Alert>}
      <Card title={t("inventory.form.identity")}>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label={t("inventory.fields.part_number")} hint={t("inventory.hints.part_number")} required
            maxLength={100} value={form.part_number} onChange={(e) => set("part_number")(e.target.value)}
            error={errors.part_number} autoFocus={!part} className="font-mono" />
          <Field label={t("inventory.fields.name")} required maxLength={200} value={form.name}
            onChange={(e) => set("name")(e.target.value)} error={errors.name} />
          <Field label={t("inventory.fields.storage_location")} maxLength={150} value={form.storage_location}
            onChange={(e) => set("storage_location")(e.target.value)} />
        </div>
        <div className="mt-4">
          <TextArea label={t("inventory.fields.description")} maxLength={10000} value={form.description}
            onChange={(e) => set("description")(e.target.value)} />
        </div>
      </Card>
      <Card title={t("inventory.form.stock")}>
        <div className="grid gap-4 sm:grid-cols-3">
          <Field label={t("inventory.fields.unit_cost")} required inputMode="decimal" value={form.unit_cost}
            onChange={(e) => set("unit_cost")(e.target.value)} error={errors.unit_cost}
            hint={t("inventory.hints.unit_cost")} className="tabular" />
          <Field label={t("inventory.fields.minimum_stock")} required inputMode="numeric" value={form.minimum_stock}
            onChange={(e) => set("minimum_stock")(e.target.value)} error={errors.minimum_stock}
            hint={t("inventory.hints.minimum_stock")} className="tabular" />
          {canOpen && (
            <Field label={t("inventory.fields.opening_quantity")} inputMode="numeric" value={form.opening_quantity}
              onChange={(e) => set("opening_quantity")(e.target.value)} error={errors.opening_quantity}
              hint={t("inventory.hints.opening_quantity")} className="tabular" />
          )}
        </div>
        {part && <p className="mt-3 text-sm text-ink-2">{t("inventory.hints.stockReadOnly")}</p>}
        <div className="mt-4 space-y-1">
          <label className={`inline-flex items-center gap-2 text-sm ${isAdmin ? "" : "text-ink-2"}`}>
            <input type="checkbox" checked={form.allow_negative_stock} disabled={!isAdmin}
              onChange={(e) => set("allow_negative_stock")(e.target.checked)}
              aria-describedby="negative-hint" aria-invalid={errors.allow_negative_stock ? true : undefined}
              className="size-4 accent-[var(--accent)]" />
            {t("inventory.fields.allow_negative_stock")}
          </label>
          <p id="negative-hint" className={`text-xs ${errors.allow_negative_stock ? "text-critical" : "text-ink-2"}`}>
            {errors.allow_negative_stock ?? (isAdmin ? t("inventory.hints.allow_negative_stock") : t("inventory.hints.negativeAdminOnly"))}
          </p>
        </div>
      </Card>
      <div className="flex flex-wrap justify-end gap-2">
        <Link to=".." relative="path" className="rounded-md border border-line px-3.5 py-2 text-sm font-medium hover:bg-surface-2">
          {t("common.cancel")}
        </Link>
        <Button type="submit" disabled={save.isPending}>
          {save.isPending ? t("common.saving") : part ? t("common.save") : t("inventory.form.create")}
        </Button>
      </div>
    </form>
  );
}

export function PartCreatePage() {
  const { t } = useTranslation();
  return (
    <div className="mx-auto max-w-4xl space-y-4">
      <PageHeader title={t("inventory.form.createTitle")} />
      <PartForm />
    </div>
  );
}

export function PartEditPage() {
  const { t } = useTranslation();
  const { partId = "" } = useParams();
  const part = usePart(partId);
  return (
    <div className="mx-auto max-w-4xl space-y-4">
      {part.data && <PageHeader title={t("inventory.form.editTitle", { code: part.data.part_number })} />}
      {part.isPending && <Spinner label={t("common.loading")} />}
      {part.error && <Alert>{errorMessage(part.error)}</Alert>}
      {part.data?.archived_at && <Alert tone="info">{t("inventory.form.archivedReadOnly")}</Alert>}
      {part.data && !part.data.archived_at && <PartForm key={part.data.updated_at} part={part.data} />}
    </div>
  );
}
