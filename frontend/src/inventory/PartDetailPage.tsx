import { useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { Link, useParams } from "react-router";

import type { SparePart, StockTransaction } from "../api/types";
import { useCompany } from "../company/CompanyContext";
import { Alert, Button, Card, ConfirmDialog, EmptyState, PageHeader, Pagination, Spinner, useToast } from "../components/ui";
import { ArchivedBadge } from "../equipment/badges";
import { errorMessage, fmt } from "../i18n";
import { LEDGER_PAGE, useLedger, usePart, usePartAction } from "./api";
import { MovementType, StockBadge } from "./badges";
import { MovementDialog } from "./MovementDialog";
import { signed } from "./values";

function Tile({ label, children, tone = "" }: { label: string; children: ReactNode; tone?: string }) {
  return (
    <div className="rounded-lg border border-line bg-surface p-3">
      <p className="text-xs text-ink-2">{label}</p>
      <p className={`tabular text-lg font-semibold ${tone}`}>{children}</p>
    </div>
  );
}


/** Where a movement came from, without exposing internal identifiers. */
function Origin({ entry }: { entry: StockTransaction }) {
  const { t } = useTranslation();
  const origin = entry.intervention_part_id ? t("inventory.ledger.intervention")
    : entry.work_order_id ? t("inventory.ledger.workOrder") : null;
  return (
    <>
      {entry.note && <span className="block whitespace-pre-line">{entry.note}</span>}
      {origin && <span className="block text-xs text-ink-2">{origin}</span>}
      {!entry.note && !origin && "—"}
    </>
  );
}

function Change({ value }: { value: number }) {
  return <span className={`tabular font-medium ${value < 0 ? "text-critical" : "text-good"}`}>{signed(value)}</span>;
}

function Ledger({ part, offset, setOffset }: { part: SparePart; offset: number; setOffset: (n: number) => void }) {
  const { t } = useTranslation();
  const tz = useCompany().company.timezone;
  const ledger = useLedger(part.id, offset);
  return (
    <Card title={t("inventory.ledger.title")}>
      {ledger.isPending && <Spinner label={t("common.loading")} />}
      {ledger.error && <Alert>{errorMessage(ledger.error)}</Alert>}
      {ledger.data && ledger.data.items.length === 0 && (
        <EmptyState title={t("inventory.ledger.empty")} body={t("inventory.ledger.emptyBody")} />
      )}
      {ledger.data && ledger.data.items.length > 0 && (
        <div aria-busy={ledger.isFetching} className={ledger.isPlaceholderData ? "opacity-70" : undefined}>
          <table className="hidden w-full text-left md:table" aria-label={t("inventory.ledger.title")}>
            <thead className="whitespace-nowrap border-b border-line text-xs uppercase tracking-wide text-ink-2">
              <tr>
                <th scope="col" className="py-2 pr-3 font-medium">{t("inventory.ledger.date")}</th>
                <th scope="col" className="py-2 pr-3 font-medium">{t("inventory.ledger.type")}</th>
                <th scope="col" className="py-2 pr-3 text-right font-medium">{t("inventory.ledger.change")}</th>
                <th scope="col" className="py-2 pr-3 text-right font-medium">{t("inventory.ledger.balance")}</th>
                <th scope="col" className="py-2 pr-3 text-right font-medium">{t("inventory.ledger.unitCost")}</th>
                <th scope="col" className="py-2 pr-3 font-medium">{t("inventory.ledger.by")}</th>
                <th scope="col" className="py-2 font-medium">{t("inventory.ledger.note")}</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line text-sm">
              {ledger.data.items.map((entry) => (
                <tr key={entry.id} className="align-top">
                  <td className="whitespace-nowrap py-2 pr-3 text-ink-2">{fmt.dateTime(entry.created_at, tz)}</td>
                  <td className="py-2 pr-3"><MovementType type={entry.transaction_type} /></td>
                  <td className="py-2 pr-3 text-right"><Change value={entry.quantity_change} /></td>
                  <td className="tabular py-2 pr-3 text-right font-semibold">{fmt.number(entry.balance_after)}</td>
                  <td className="tabular py-2 pr-3 text-right">{entry.unit_cost == null ? "—" : fmt.money(entry.unit_cost)}</td>
                  <td className="whitespace-nowrap py-2 pr-3">{entry.created_by?.full_name ?? t("inventory.ledger.unknownPerson")}</td>
                  <td className="py-2"><Origin entry={entry} /></td>
                </tr>
              ))}
            </tbody>
          </table>
          <ul className="divide-y divide-line md:hidden">
            {ledger.data.items.map((entry) => (
              <li key={entry.id} className="py-2.5 text-sm">
                <div className="flex items-start justify-between gap-2">
                  <MovementType type={entry.transaction_type} />
                  <span className="text-right">
                    <Change value={entry.quantity_change} />
                    <span className="block text-xs text-ink-2">
                      {t("inventory.ledger.balance")} <span className="tabular font-semibold text-ink">{fmt.number(entry.balance_after)}</span>
                    </span>
                  </span>
                </div>
                <p className="text-xs text-ink-2">
                  {fmt.dateTime(entry.created_at, tz)} · {entry.created_by?.full_name ?? t("inventory.ledger.unknownPerson")}
                  {entry.unit_cost != null && ` · ${fmt.money(entry.unit_cost)}`}
                </p>
                <div className="mt-1"><Origin entry={entry} /></div>
              </li>
            ))}
          </ul>
          <p className="mt-3 text-xs text-ink-2">{t("inventory.ledger.costNote")}</p>
          <div className="mt-3">
            <Pagination total={ledger.data.total} limit={LEDGER_PAGE} offset={offset} onChange={setOffset} />
          </div>
        </div>
      )}
    </Card>
  );
}

export function PartDetailPage() {
  const { t } = useTranslation();
  const { partId = "" } = useParams();
  const { can, company } = useCompany();
  const tz = company.timezone;
  const toast = useToast();
  const part = usePart(partId);
  const action = usePartAction(partId);
  const [offset, setOffset] = useState(0);
  // The first ledger page tells whether an opening balance is still possible (shared cache).
  const firstPage = useLedger(partId, 0);
  const [confirmArchive, setConfirmArchive] = useState(false);
  const [moving, setMoving] = useState(false);

  const back = (
    <Link to=".." relative="path" className="text-sm text-ink-2 hover:text-ink hover:underline">
      ← {t("inventory.detail.back")}
    </Link>
  );
  if (part.isPending) return <Spinner label={t("common.loading")} />;
  if (part.error) return <div className="space-y-3">{back}<Alert>{errorMessage(part.error)}</Alert></div>;
  const p = part.data;
  const manage = can("spare_part.manage");
  const transact = can("inventory.transact") && !p.archived_at;
  const qtyTone = p.archived_at ? "" : p.quantity_on_hand < 0 || (p.is_low_stock && p.quantity_on_hand === 0)
    ? "text-critical" : p.is_low_stock ? "text-warning-ink" : "";

  return (
    <div className="space-y-4">
      <PageHeader back={back}
        title={<><span className="font-mono">{p.part_number}</span> · {p.name}</>}
        subtitle={<span className="inline-flex flex-wrap items-center gap-3">
          <StockBadge part={p} />
          {p.allow_negative_stock && <span className="text-xs text-ink-2">{t("inventory.badges.negativeAllowed")}</span>}
          {p.archived_at && <ArchivedBadge />}
        </span>}
        actions={<>
          {transact && <Button onClick={() => setMoving(true)}><span aria-hidden>⇅</span> {t("inventory.detail.record")}</Button>}
          {manage && (p.archived_at ? (
            <Button variant="secondary" disabled={action.isPending}
              onClick={() => action.mutate("restore", { onSuccess: () => toast(t("inventory.detail.restored")) })}>
              {t("common.restore")}
            </Button>
          ) : (
            <>
              <Link to="edit" className="rounded-md border border-line bg-surface px-3.5 py-2 text-sm font-medium hover:bg-surface-2">
                {t("common.edit")}
              </Link>
              <Button variant="secondary" onClick={() => { action.reset(); setConfirmArchive(true); }}>
                {t("common.archive")}
              </Button>
            </>
          ))}
        </>} />

      {p.archived_at && (
        <Alert tone="info">{t("inventory.detail.archivedBanner", { date: fmt.day(p.archived_at, tz) })}</Alert>
      )}
      {!p.archived_at && p.quantity_on_hand < 0 && (
        <Alert>{t("inventory.detail.negativeBanner", { qty: fmt.number(p.quantity_on_hand) })}</Alert>
      )}
      {!p.archived_at && p.quantity_on_hand >= 0 && p.is_low_stock && (
        <div role="status" className="rounded-md bg-warning-wash px-3 py-2 text-sm text-warning-ink">
          <span aria-hidden>▼ </span>
          {t("inventory.detail.lowBanner", { qty: fmt.number(p.quantity_on_hand), min: fmt.number(p.minimum_stock) })}
        </div>
      )}
      {action.error && !confirmArchive && <Alert>{errorMessage(action.error)}</Alert>}

      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Tile label={t("inventory.detail.onHand")} tone={qtyTone}>{fmt.number(p.quantity_on_hand)}</Tile>
        <Tile label={t("inventory.detail.minimum")}>{fmt.number(p.minimum_stock)}</Tile>
        <Tile label={t("inventory.detail.unitCost")}>{fmt.money(p.unit_cost)}</Tile>
        <Tile label={t("inventory.detail.value")}>{fmt.money(p.stock_value)}</Tile>
      </div>

      <Card>
        <dl className="grid gap-4 sm:grid-cols-2">
          <div>
            <dt className="text-xs text-ink-2">{t("inventory.detail.location")}</dt>
            <dd className="text-sm">{p.storage_location ?? "—"}</dd>
          </div>
          <div>
            <dt className="text-xs text-ink-2">{t("inventory.detail.negativePolicy")}</dt>
            <dd className="text-sm">{p.allow_negative_stock ? t("inventory.detail.negativeYes") : t("inventory.detail.negativeNo")}</dd>
          </div>
        </dl>
        {p.description && (
          <div className="mt-4 border-t border-line pt-3">
            <p className="mb-1 text-xs text-ink-2">{t("inventory.detail.description")}</p>
            <p className="whitespace-pre-line text-sm">{p.description}</p>
          </div>
        )}
        <p className="mt-4 border-t border-line pt-3 text-xs text-ink-2">
          {t("inventory.detail.createdAt", { date: fmt.day(p.created_at, tz) })} ·{" "}
          {t("inventory.detail.updatedAt", { date: fmt.day(p.updated_at, tz) })}
        </p>
      </Card>

      <Ledger part={p} offset={offset} setOffset={setOffset} />

      {transact && (
        <MovementDialog part={p} open={moving} onClose={() => setMoving(false)}
          hasMovements={!firstPage.data || firstPage.data.total > 0} />
      )}
      <ConfirmDialog open={confirmArchive} title={t("inventory.detail.archiveTitle", { code: p.part_number })}
        body={t("inventory.detail.archiveBody")} confirmLabel={t("common.archive")} busy={action.isPending}
        error={action.error ? errorMessage(action.error) : null} onClose={() => setConfirmArchive(false)}
        onConfirm={() => action.mutate("archive", {
          onSuccess: () => {
            toast(t("inventory.detail.archived"));
            setConfirmArchive(false);
          },
        })} />
    </div>
  );
}
