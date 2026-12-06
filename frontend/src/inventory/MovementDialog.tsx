import { useEffect, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";

import { ApiError } from "../api/client";
import type { ManualTransactionType, SparePart, TransactionInput } from "../api/types";
import { useCompany } from "../company/CompanyContext";
import { Alert, Button, Dialog, Field, SelectField, TextArea, useToast } from "../components/ui";
import { errorMessage, fmt } from "../i18n";
import { useRecordMovement, useWorkOrderSearch } from "./api";
import { parseMoney, parseQuantity, signed } from "./values";

type Errors = Partial<Record<"quantity" | "unit_cost" | "note", string>>;

/**
 * Records one ledger movement. The stock is never edited: the API applies the movement and
 * returns the resulting balance, which is what the user is shown. Client checks (quantity,
 * reason, available stock) only give early feedback; the API decides.
 */
export function MovementDialog({ part, hasMovements, open, onClose }: {
  part: SparePart;
  /** False only when the ledger is known to be empty (an opening balance is then possible). */
  hasMovements: boolean;
  open: boolean;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const { can } = useCompany();
  const toast = useToast();
  const record = useRecordMovement(part.id);
  const types: ManualTransactionType[] = hasMovements
    ? ["receipt", "return", "adjustment"]
    : ["opening_balance", "receipt", "return", "adjustment"];

  const [type, setType] = useState<ManualTransactionType>(types[0]!);
  const [quantity, setQuantity] = useState("");
  const [direction, setDirection] = useState<"add" | "remove">("remove");
  const [unitCost, setUnitCost] = useState("");
  const [updateCost, setUpdateCost] = useState(false);
  const [workOrderSearch, setWorkOrderSearch] = useState("");
  const [debounced, setDebounced] = useState("");
  const [workOrderId, setWorkOrderId] = useState("");
  const [note, setNote] = useState("");
  const [errors, setErrors] = useState<Errors>({});
  const [confirming, setConfirming] = useState(false);
  // The API refused the movement for lack of stock: the message follows the refetched balance.
  const [rejected, setRejected] = useState(false);

  const linkWorkOrder = type === "return" && can("work_order.view");
  const workOrders = useWorkOrderSearch(debounced, open && linkWorkOrder);
  useEffect(() => {
    const timer = setTimeout(() => setDebounced(workOrderSearch.trim()), 300);
    return () => clearTimeout(timer);
  }, [workOrderSearch]);

  // A fresh form each time the dialog opens.
  useEffect(() => {
    if (!open) return;
    setType(types[0]!);
    setQuantity("");
    setDirection("remove");
    setUnitCost("");
    setUpdateCost(false);
    setWorkOrderSearch("");
    setWorkOrderId("");
    setNote("");
    setErrors({});
    setConfirming(false);
    setRejected(false);
    record.reset();
  }, [open]); // eslint-disable-line react-hooks/exhaustive-deps

  const amount = parseQuantity(quantity, 1);
  const change = amount === null ? null : type === "adjustment" && direction === "remove" ? -amount : amount;
  const after = change === null ? null : part.quantity_on_hand + change;
  const withCost = type === "receipt" || type === "opening_balance";

  function validate(): Errors {
    const found: Errors = {};
    if (amount === null) found.quantity = t("inventory.movement.invalidQuantity");
    else if (after !== null && after < 0 && !part.allow_negative_stock) {
      found.quantity = t("inventory.movement.insufficient", { qty: fmt.number(part.quantity_on_hand) });
    }
    if (withCost && unitCost.trim() && parseMoney(unitCost) === null) found.unit_cost = t("inventory.form.invalidMoney");
    if (type === "receipt" && updateCost && !unitCost.trim()) found.unit_cost = t("inventory.movement.required");
    if (type === "adjustment" && !note.trim()) found.note = t("inventory.movement.required");
    return found;
  }

  function body(): TransactionInput {
    const cost = withCost && unitCost.trim() ? parseMoney(unitCost) : null;
    return {
      transaction_type: type,
      quantity: change!,
      ...(cost !== null && { unit_cost: cost }),
      ...(type === "receipt" && updateCost && cost !== null && { update_unit_cost: true }),
      ...(type === "return" && workOrderId && { work_order_id: workOrderId }),
      ...(note.trim() && { note: note.trim() }),
    };
  }

  function send() {
    record.mutate(body(), {
      onSuccess: (entry) => {
        toast(t("inventory.movement.recorded", {
          type: t(`inventory.types.${entry.transaction_type}`), balance: fmt.number(entry.balance_after),
        }));
        onClose();
      },
      onError: (err) => {
        if (err instanceof ApiError && err.code === "insufficient_stock") {
          setConfirming(false);
          setErrors({});
          setRejected(true);
        }
      },
    });
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    const found = validate();
    setErrors(found);
    if (Object.keys(found).length) return;
    if (type === "adjustment") setConfirming(true); // adjustments are confirmed explicitly
    else send();
  }

  const apiError = record.error && !(record.error instanceof ApiError && record.error.code === "insufficient_stock")
    ? errorMessage(record.error) : null;

  if (confirming && change !== null && after !== null) {
    return (
      <Dialog open={open} title={t("inventory.movement.confirmTitle")} onClose={onClose} footer={
        <>
          <Button variant="secondary" onClick={() => setConfirming(false)} disabled={record.isPending}>
            {t("inventory.movement.back")}
          </Button>
          <Button variant={change < 0 ? "danger" : "primary"} onClick={send} disabled={record.isPending}>
            {record.isPending ? t("common.saving") : t("inventory.movement.confirm")}
          </Button>
        </>
      }>
        <p className="text-sm">
          {t("inventory.movement.confirmBody", {
            code: part.part_number, before: fmt.number(part.quantity_on_hand), after: fmt.number(after), change: signed(change),
          })}
        </p>
        <p className="rounded-md bg-surface-2 px-3 py-2 text-sm"><span className="text-ink-2">{t("inventory.movement.reason")} :</span> {note.trim()}</p>
        {after < 0 && <Alert tone="info">{t("inventory.movement.negativeWarning")}</Alert>}
        {apiError && <Alert>{apiError}</Alert>}
      </Dialog>
    );
  }

  return (
    <Dialog open={open} title={t("inventory.movement.title", { code: part.part_number })} onClose={onClose} footer={
      <>
        <Button variant="secondary" onClick={onClose} disabled={record.isPending}>{t("common.cancel")}</Button>
        <Button type="submit" form="movement-form" disabled={record.isPending}>
          {record.isPending ? t("common.saving") : type === "adjustment" ? t("inventory.movement.review") : t("inventory.movement.submit")}
        </Button>
      </>
    }>
      <form id="movement-form" onSubmit={submit} noValidate className="space-y-4">
        <fieldset>
          <legend className="mb-1.5 text-sm font-medium">{t("inventory.movement.type")}</legend>
          <div className="grid gap-2 sm:grid-cols-2">
            {types.map((value) => (
              <label key={value} className={`flex cursor-pointer gap-2 rounded-md border px-3 py-2 text-sm ${
                type === value ? "border-accent bg-surface-2" : "border-line"}`}>
                <input type="radio" name="movement-type" value={value} checked={type === value}
                  onChange={() => { setType(value); setErrors({}); }} className="mt-0.5 accent-[var(--accent)]" />
                <span>
                  <span className="block font-medium">{t(`inventory.types.${value}`)}</span>
                  <span className="block text-xs text-ink-2">{t(`inventory.typeHelp.${value}`)}</span>
                </span>
              </label>
            ))}
          </div>
        </fieldset>

        {type === "adjustment" && (
          <SelectField label={t("inventory.movement.direction")} value={direction}
            onChange={(e) => { setDirection(e.target.value as "add" | "remove"); setErrors((x) => ({ ...x, quantity: undefined })); }}>
            <option value="remove">{t("inventory.movement.remove")}</option>
            <option value="add">{t("inventory.movement.add")}</option>
          </SelectField>
        )}

        <Field label={t("inventory.movement.quantity")} required inputMode="numeric" value={quantity}
          onChange={(e) => { setQuantity(e.target.value); setRejected(false); setErrors((x) => ({ ...x, quantity: undefined })); }}
          error={errors.quantity ?? (rejected
            ? t("inventory.movement.insufficient", { qty: fmt.number(part.quantity_on_hand) }) : undefined)} className="tabular" autoFocus
          hint={after === null
            ? t("inventory.movement.available", { qty: fmt.number(part.quantity_on_hand) })
            : `${t("inventory.movement.available", { qty: fmt.number(part.quantity_on_hand) })} · ${t("inventory.movement.resulting", { qty: fmt.number(after) })}`} />
        {after !== null && after < 0 && part.allow_negative_stock && (
          <Alert tone="info">{t("inventory.movement.negativeWarning")}</Alert>
        )}

        {withCost && (
          <Field label={t("inventory.movement.unitCost")} inputMode="decimal" value={unitCost}
            onChange={(e) => { setUnitCost(e.target.value); setErrors((x) => ({ ...x, unit_cost: undefined })); }}
            error={errors.unit_cost} hint={t("inventory.movement.unitCostHint")} className="tabular" />
        )}
        {type === "receipt" && (
          <div className="space-y-1">
            <label className="inline-flex items-center gap-2 text-sm">
              <input type="checkbox" checked={updateCost} onChange={(e) => setUpdateCost(e.target.checked)}
                className="size-4 accent-[var(--accent)]" />
              {t("inventory.movement.updateCost")}
            </label>
            <p className="text-xs text-ink-2">{t("inventory.movement.updateCostHint")}</p>
          </div>
        )}

        {linkWorkOrder && (
          <div className="space-y-2">
            <Field label={t("inventory.movement.workOrderSearch")} type="search" value={workOrderSearch} maxLength={100}
              onChange={(e) => { setWorkOrderSearch(e.target.value); setWorkOrderId(""); }} />
            <SelectField label={t("inventory.movement.workOrder")} value={workOrderId}
              onChange={(e) => setWorkOrderId(e.target.value)} disabled={workOrders.isPending && workOrders.fetchStatus !== "idle"}>
              <option value="">{t("inventory.movement.workOrderNone")}</option>
              {workOrders.data?.items.map((wo) => (
                <option key={wo.id} value={wo.id}>{wo.reference} — {wo.title}</option>
              ))}
            </SelectField>
          </div>
        )}

        <TextArea label={type === "adjustment" ? t("inventory.movement.reason") : t("inventory.movement.note")}
          required={type === "adjustment"} maxLength={2000} value={note}
          onChange={(e) => { setNote(e.target.value); setErrors((x) => ({ ...x, note: undefined })); }}
          error={errors.note} hint={type === "adjustment" ? t("inventory.movement.reasonHint") : undefined} />

        {apiError && <Alert>{apiError}</Alert>}
      </form>
    </Dialog>
  );
}
