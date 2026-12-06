import { useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import { ApiError } from "../api/client";
import type { Intervention, InterventionInput, SparePart, WorkOrderDetail } from "../api/types";
import { useCompany } from "../company/CompanyContext";
import { Alert, Button, Card, Dialog, Field, Spinner, TextArea, useToast } from "../components/ui";
import { errorMessage, fmt } from "../i18n";
import { MAX_QUANTITY, parseQuantity } from "../inventory/values";
import { useInterventions, usePartSearch, usePartsUsed, useSaveIntervention, useUsePart } from "./api";
import { AssigneePicker, moneyInput, parseMoney, personName, useDebounced } from "./components";
import { workOrderRights } from "./rules";
import { isoToZoned, nowZoned, zonedToIso } from "./time";

/** The API refuses times more than 5 minutes ahead (`timestamp_in_future`); checked early here. */
const FUTURE_TOLERANCE_MS = 5 * 60_000;

interface FormState {
  work_performed: string;
  failure_symptoms: string;
  root_cause: string;
  started_at: string;
  completed_at: string;
  labor_minutes: string;
  labor_cost: string;
  other_cost: string;
  performed_by: string[];
}
type Errors = Partial<Record<keyof FormState, string>>;

function InterventionDialog({ workOrder, intervention, onClose }: {
  workOrder: WorkOrderDetail;
  intervention?: Intervention;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const { can, company } = useCompany();
  const toast = useToast();
  const save = useSaveIntervention(workOrder.id, intervention?.id);
  const tz = company.timezone;
  const [form, setForm] = useState<FormState>(() => ({
    work_performed: intervention?.work_performed ?? "",
    failure_symptoms: intervention?.failure_symptoms ?? "",
    root_cause: intervention?.root_cause ?? "",
    started_at: intervention ? isoToZoned(intervention.started_at, tz) : nowZoned(tz),
    completed_at: intervention?.completed_at ? isoToZoned(intervention.completed_at, tz) : "",
    labor_minutes: intervention?.labor_minutes == null ? "" : String(intervention.labor_minutes),
    labor_cost: intervention ? moneyInput(intervention.labor_cost) : "0,00",
    other_cost: intervention ? moneyInput(intervention.other_cost) : "0,00",
    performed_by: [],
  }));
  const [errors, setErrors] = useState<Errors>({});
  const formId = "intervention-form";

  const set = <K extends keyof FormState>(key: K) => (value: FormState[K]) => {
    setForm((f) => ({ ...f, [key]: value }));
    setErrors((e) => ({ ...e, [key]: undefined }));
  };

  function validate(): [Errors, Partial<InterventionInput>] {
    const found: Errors = {};
    const started = zonedToIso(form.started_at, tz);
    const completed = form.completed_at ? zonedToIso(form.completed_at, tz) : null;
    const limit = Date.now() + FUTURE_TOLERANCE_MS;
    if (!form.work_performed.trim()) found.work_performed = t("maintenance.form.required");
    if (!started) found.started_at = t("maintenance.form.required");
    else if (Date.parse(started) > limit) found.started_at = t("interventions.future");
    if (form.completed_at && !completed) found.completed_at = t("interventions.invalidTime");
    else if (completed && Date.parse(completed) > limit) found.completed_at = t("interventions.future");
    else if (completed && started && completed < started) found.completed_at = t("interventions.beforeStart");
    const minutes = form.labor_minutes.trim() ? parseQuantity(form.labor_minutes) : null;
    if (form.labor_minutes.trim() && (minutes === null || minutes > 60 * 24 * 31)) {
      found.labor_minutes = t("interventions.invalidMinutes");
    }
    const labor = parseMoney(form.labor_cost);
    const other = parseMoney(form.other_cost);
    if (labor === null) found.labor_cost = t("inventory.form.invalidMoney");
    if (other === null) found.other_cost = t("inventory.form.invalidMoney");
    const body: Partial<InterventionInput> = {
      work_performed: form.work_performed.trim(),
      failure_symptoms: form.failure_symptoms.trim() || null,
      root_cause: form.root_cause.trim() || null,
      started_at: started ?? "",
      completed_at: completed,
      labor_minutes: minutes,
      labor_cost: labor ?? "0.00",
      other_cost: other ?? "0.00",
      ...(!intervention && form.performed_by[0] && { performed_by_membership_id: form.performed_by[0] }),
    };
    return [found, body];
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    const [found, body] = validate();
    setErrors(found);
    if (Object.keys(found).length) return;
    let payload = body;
    if (intervention) {
      // Only what changed (an unchanged edit is not sent).
      const before: Record<string, unknown> = {
        work_performed: intervention.work_performed, failure_symptoms: intervention.failure_symptoms,
        root_cause: intervention.root_cause, started_at: intervention.started_at, completed_at: intervention.completed_at,
        labor_minutes: intervention.labor_minutes, labor_cost: Number(intervention.labor_cost).toFixed(2),
        other_cost: Number(intervention.other_cost).toFixed(2),
      };
      const sameInstant = (a: unknown, b: unknown) => typeof a === "string" && typeof b === "string"
        && !Number.isNaN(Date.parse(a)) && Date.parse(a) === Date.parse(b);
      payload = Object.fromEntries(Object.entries(body).filter(([key, value]) =>
        value !== before[key] && !sameInstant(value, before[key])));
      if (Object.keys(payload).length === 0) {
        toast(t("maintenance.form.unchanged"));
        return;
      }
      // The API recomputes the minutes from the times whenever a time is sent without them.
      const timesChanged = "started_at" in payload || "completed_at" in payload;
      if (body.labor_minutes != null) {
        if (timesChanged) payload.labor_minutes = body.labor_minutes; // keep the minutes typed in
      } else if ("labor_minutes" in payload || timesChanged) {
        // Left empty: derived from the times, as on creation.
        delete payload.labor_minutes;
        payload.started_at = body.started_at;
      }
      // The API needs one of its main fields in every edit (`_require_any`): send the description too.
      payload.work_performed = body.work_performed;
    }
    try {
      await save.mutateAsync(payload);
      toast(intervention ? t("interventions.updated") : t("interventions.recorded"));
      onClose();
    } catch (err) {
      if (err instanceof ApiError && err.code === "timestamp_in_future") setErrors({ started_at: errorMessage(err) });
      if (err instanceof ApiError && err.code === "invalid_time_range") setErrors({ completed_at: errorMessage(err) });
    }
  }

  const fieldError = save.error instanceof ApiError
    && ["timestamp_in_future", "invalid_time_range"].includes(save.error.code);

  return (
    <Dialog open title={intervention ? t("interventions.editTitle") : t("interventions.recordTitle", { reference: workOrder.reference })}
      onClose={onClose} footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={save.isPending}>{t("common.cancel")}</Button>
          <Button type="submit" form={formId} disabled={save.isPending}>
            {save.isPending ? t("common.saving") : t("common.save")}
          </Button>
        </>
      }>
      <form id={formId} onSubmit={(e) => void submit(e)} noValidate className="space-y-3">
        <TextArea label={t("interventions.workPerformed")} required maxLength={10000} value={form.work_performed}
          error={errors.work_performed} autoFocus onChange={(e) => set("work_performed")(e.target.value)} />
        <div className="grid gap-3 sm:grid-cols-2">
          <TextArea label={t("interventions.symptoms")} maxLength={10000} value={form.failure_symptoms}
            onChange={(e) => set("failure_symptoms")(e.target.value)} />
          <TextArea label={t("interventions.rootCause")} maxLength={10000} value={form.root_cause}
            onChange={(e) => set("root_cause")(e.target.value)} />
          <Field label={t("interventions.startedAt")} type="datetime-local" required value={form.started_at}
            error={errors.started_at} onChange={(e) => set("started_at")(e.target.value)}
            hint={t("maintenance.timeHint", { tz })} />
          <Field label={t("interventions.completedAt")} type="datetime-local" value={form.completed_at}
            error={errors.completed_at} onChange={(e) => set("completed_at")(e.target.value)} />
          <Field label={t("interventions.laborMinutes")} inputMode="numeric" value={form.labor_minutes}
            error={errors.labor_minutes} hint={t("interventions.laborMinutesHint")}
            onChange={(e) => set("labor_minutes")(e.target.value)} className="tabular" />
          <div className="grid grid-cols-2 gap-3">
            <Field label={t("interventions.laborCost")} inputMode="decimal" value={form.labor_cost}
              error={errors.labor_cost} onChange={(e) => set("labor_cost")(e.target.value)} className="tabular" />
            <Field label={t("interventions.otherCost")} inputMode="decimal" value={form.other_cost}
              error={errors.other_cost} onChange={(e) => set("other_cost")(e.target.value)} className="tabular" />
          </div>
        </div>
        {!intervention && can("work_order.manage") && (
          <AssigneePicker single value={form.performed_by} onChange={set("performed_by")}
            legend={t("interventions.performedBy")} />
        )}
        {save.error && !fieldError && <Alert>{errorMessage(save.error)}</Alert>}
      </form>
    </Dialog>
  );
}

/** Consumes a spare part through the API; the database writes the ledger entry at the current cost. */
function UsePartDialog({ workOrder, intervention, onClose }: {
  workOrder: WorkOrderDetail;
  intervention: Intervention;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const toast = useToast();
  const use = useUsePart(workOrder.id, intervention.id);
  const [search, setSearch] = useState("");
  const debounced = useDebounced(search);
  const parts = usePartSearch(debounced, true);
  const [part, setPart] = useState<SparePart | null>(null);
  const [quantity, setQuantity] = useState("1");
  const [error, setError] = useState<string | null>(null);
  // The chosen part stays listed (and checked) even when a new search no longer returns it.
  const options = part && !parts.data?.items.some((p) => p.id === part.id)
    ? [part, ...(parts.data?.items ?? [])] : (parts.data?.items ?? []);
  const formId = "use-part-form";

  async function submit(event: FormEvent) {
    event.preventDefault();
    const amount = parseQuantity(quantity, 1);
    if (!part) return setError(t("interventions.choosePart"));
    if (amount === null || amount > MAX_QUANTITY) return setError(t("inventory.movement.invalidQuantity"));
    if (!part.allow_negative_stock && amount > part.quantity_on_hand) {
      return setError(t("inventory.movement.insufficient", { qty: fmt.number(part.quantity_on_hand) }));
    }
    try {
      const used = await use.mutateAsync({ spare_part_id: part.id, quantity: amount });
      toast(t("interventions.partUsed", { code: used.part_number, qty: used.quantity_used }));
      onClose();
    } catch (err) {
      if (err instanceof ApiError && err.code === "insufficient_stock") {
        // Show the real balance.
        void parts.refetch().then((r) => setPart((current) => r.data?.items.find((p) => p.id === current?.id) ?? current));
        setError(errorMessage(err));
      }
    }
  }

  const apiError = use.error && !(use.error instanceof ApiError && use.error.code === "insufficient_stock")
    ? errorMessage(use.error) : null;

  return (
    <Dialog open title={t("interventions.usePartTitle", { reference: workOrder.reference })} onClose={onClose} footer={
      <>
        <Button variant="secondary" onClick={onClose} disabled={use.isPending}>{t("common.cancel")}</Button>
        <Button type="submit" form={formId} disabled={use.isPending}>{t("interventions.usePart")}</Button>
      </>
    }>
      <form id={formId} onSubmit={(e) => void submit(e)} noValidate className="space-y-3">
        <Field label={t("interventions.partSearch")} type="search" value={search} maxLength={100} autoFocus
          placeholder={t("inventory.searchPlaceholder")} onChange={(e) => setSearch(e.target.value)} />
        <div className="space-y-1.5">
          <label htmlFor="use-part" className="block text-sm font-medium">{t("interventions.part")}</label>
          <select id="use-part" value={part?.id ?? ""} onChange={(e) => {
            setPart(options.find((p) => p.id === e.target.value) ?? null);
            setError(null);
          }}
            className="block w-full rounded-md border border-line bg-surface px-3 py-2 text-sm text-ink
              focus:border-accent focus:outline-2 focus:outline-accent/30">
            <option value="">{parts.isFetching ? t("common.loading") : t("interventions.choosePart")}</option>
            {options.map((p) => (
              <option key={p.id} value={p.id}>
                {p.part_number} — {p.name} ({t("interventions.inStock", { qty: fmt.number(p.quantity_on_hand) })})
              </option>
            ))}
          </select>
        </div>
        <Field label={t("inventory.movement.quantity")} inputMode="numeric" required value={quantity}
          onChange={(e) => { setQuantity(e.target.value); setError(null); }} error={error} className="tabular"
          hint={part ? t("interventions.costHint", { cost: fmt.money(part.unit_cost) }) : undefined} />
        <p className="text-xs text-ink-2">{t("interventions.usePartNote")}</p>
        {apiError && <Alert>{apiError}</Alert>}
      </form>
    </Dialog>
  );
}

function PartsUsed({ workOrder, intervention }: { workOrder: WorkOrderDetail; intervention: Intervention }) {
  const { t } = useTranslation();
  const { can } = useCompany();
  const parts = usePartsUsed(workOrder.id, intervention.id);
  if (parts.isPending) return <Spinner label={t("common.loading")} />;
  if (parts.error) return <Alert>{errorMessage(parts.error)}</Alert>;
  if (parts.data.length === 0) return null;
  return (
    <ul className="mt-2 space-y-0.5 text-sm">
      {parts.data.map((p) => (
        <li key={p.id} className="flex flex-wrap justify-between gap-2">
          <span>
            <span aria-hidden>⚙ </span>
            {can("spare_part.view")
              ? <Link to={`../../inventory/${p.spare_part_id}`} relative="path" className="font-mono text-accent hover:underline">{p.part_number}</Link>
              : <span className="font-mono">{p.part_number}</span>} · {p.name} × {p.quantity_used}
          </span>
          <span className="tabular text-ink-2">{fmt.money(p.total_cost)}</span>
        </li>
      ))}
    </ul>
  );
}

export function Interventions({ workOrder }: { workOrder: WorkOrderDetail }) {
  const { t } = useTranslation();
  const company = useCompany();
  const list = useInterventions(workOrder.id);
  const rights = workOrderRights(workOrder, company);
  const [recording, setRecording] = useState(false);
  const [editing, setEditing] = useState<Intervention | null>(null);
  const [usingFor, setUsingFor] = useState<Intervention | null>(null);
  const tz = company.company.timezone;
  const canUseParts = rights.record && company.can("spare_part.view");
  const canEdit = (i: Intervention) => rights.open && rights.worker && company.can("intervention.record")
    && (rights.manager || i.performed_by.membership_id === company.membership_id);

  const total = (list.data ?? []).reduce((sum, i) => sum + Number(i.labor_cost) + Number(i.other_cost) + Number(i.parts_cost), 0);

  return (
    <Card title={t("interventions.title")} actions={rights.record && (
      <Button variant="secondary" onClick={() => setRecording(true)}><span aria-hidden>+</span> {t("interventions.record")}</Button>
    )}>
      {!rights.working && rights.open && rights.worker && (
        <p className="mb-2 text-sm text-ink-2">{t("interventions.startFirst")}</p>
      )}
      {list.isPending && <Spinner label={t("common.loading")} />}
      {list.error && <Alert>{errorMessage(list.error)}</Alert>}
      {list.data?.length === 0 && <p className="text-sm text-ink-2">{t("interventions.empty")}</p>}
      {list.data && list.data.length > 0 && (
        <>
          <ul className="divide-y divide-line">
            {list.data.map((i) => {
              const cost = Number(i.labor_cost) + Number(i.other_cost) + Number(i.parts_cost);
              return (
                <li key={i.id} className="py-3">
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div className="min-w-0">
                      <p className="text-xs text-ink-2">
                        {fmt.dateTime(i.started_at, tz)}
                        {i.completed_at && ` → ${fmt.time(i.completed_at, tz)}`}
                        {" · "}{personName(i.performed_by, t("maintenance.unknownPerson"))}
                        {i.labor_minutes != null && ` · ${t("common.minutes", { value: fmt.number(i.labor_minutes) })}`}
                      </p>
                      <p className="mt-1 whitespace-pre-line text-sm">{i.work_performed}</p>
                      {i.failure_symptoms && <p className="mt-1 text-sm"><span className="text-ink-2">{t("interventions.symptoms")} : </span>{i.failure_symptoms}</p>}
                      {i.root_cause && <p className="text-sm"><span className="text-ink-2">{t("interventions.rootCause")} : </span>{i.root_cause}</p>}
                    </div>
                    <div className="text-right text-sm">
                      <p className="tabular font-medium">{fmt.money(cost)}</p>
                      <p className="tabular text-xs text-ink-2">
                        {t("interventions.costBreakdown", {
                          labor: fmt.money(i.labor_cost), parts: fmt.money(i.parts_cost), other: fmt.money(i.other_cost),
                        })}
                      </p>
                    </div>
                  </div>
                  <PartsUsed workOrder={workOrder} intervention={i} />
                  {(canUseParts || canEdit(i)) && (
                    <div className="mt-2 flex flex-wrap gap-1">
                      {canUseParts && (
                        <Button variant="ghost" onClick={() => setUsingFor(i)}>
                          <span aria-hidden>⚙</span> {t("interventions.usePart")}
                        </Button>
                      )}
                      {canEdit(i) && (
                        <Button variant="ghost" onClick={() => setEditing(i)}>{t("common.edit")}</Button>
                      )}
                    </div>
                  )}
                </li>
              );
            })}
          </ul>
          <p className="mt-2 border-t border-line pt-2 text-right text-sm">
            {t("interventions.total")} <span className="tabular font-semibold">{fmt.money(total)}</span>
          </p>
        </>
      )}
      {recording && <InterventionDialog workOrder={workOrder} onClose={() => setRecording(false)} />}
      {editing && <InterventionDialog workOrder={workOrder} intervention={editing} onClose={() => setEditing(null)} />}
      {usingFor && <UsePartDialog workOrder={workOrder} intervention={usingFor} onClose={() => setUsingFor(null)} />}
    </Card>
  );
}
