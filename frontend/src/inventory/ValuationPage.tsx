import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import { useCompany } from "../company/CompanyContext";
import { Alert, Button, Card, EmptyState, PageHeader, Pagination, Spinner, useToast } from "../components/ui";
import { errorMessage, fmt } from "../i18n";
import { exportStock, useParts, useValuation } from "./api";
import { StockBadge } from "./badges";

const PAGE_SIZE = 50;

/**
 * Stock value at each active part's current unit cost (what the API computes). Company
 * totals come from the dashboard figures, which need `analytics.view`; the per-part values
 * are shown to everyone who can see the stock.
 */
export function ValuationPage() {
  const { t } = useTranslation();
  const { company, can } = useCompany();
  const toast = useToast();
  const [offset, setOffset] = useState(0);
  const [exportError, setExportError] = useState<string | null>(null);
  const [exporting, setExporting] = useState(false);
  const totals = useValuation(can("analytics.view"));
  const parts = useParts({ limit: PAGE_SIZE, offset });
  const total = totals.data ? Number(totals.data.stock_value) : null;

  async function exportCsv() {
    setExportError(null);
    setExporting(true);
    try {
      await exportStock(company.id, false);
      toast(t("inventory.valuation.exported"));
    } catch (err) {
      setExportError(errorMessage(err));
    } finally {
      setExporting(false);
    }
  }

  return (
    <div className="space-y-4">
      <PageHeader title={t("inventory.valuation.title")} subtitle={t("inventory.valuation.subtitle")}
        actions={can("report.export") && (
          <Button variant="secondary" onClick={() => void exportCsv()} disabled={exporting}>
            <span aria-hidden>↓</span> {t("inventory.valuation.export")}
          </Button>
        )} />
      {exportError && <Alert>{exportError}</Alert>}

      {can("analytics.view") ? (
        <div className="grid gap-3 sm:grid-cols-3">
          {totals.isPending && <Spinner label={t("common.loading")} />}
          {totals.error && <Alert>{errorMessage(totals.error)}</Alert>}
          {totals.data && (
            <>
              <div className="rounded-lg border border-line bg-surface p-4">
                <p className="text-xs text-ink-2">{t("inventory.valuation.totalValue")}</p>
                <p className="tabular text-2xl font-semibold">{fmt.money(totals.data.stock_value)}</p>
              </div>
              <div className="rounded-lg border border-line bg-surface p-4">
                <p className="text-xs text-ink-2">{t("inventory.valuation.activeParts")}</p>
                <p className="tabular text-2xl font-semibold">{fmt.number(totals.data.active_parts)}</p>
              </div>
              <Link to="..?low_stock=true" relative="path"
                className="rounded-lg border border-line bg-surface p-4 hover:bg-surface-2">
                <p className="text-xs text-ink-2">{t("inventory.valuation.lowStock")}</p>
                <p className={`tabular text-2xl font-semibold ${totals.data.low_stock ? "text-warning-ink" : ""}`}>
                  {totals.data.low_stock > 0 && <span aria-hidden className="text-base">▼ </span>}
                  {fmt.number(totals.data.low_stock)}
                </p>
              </Link>
            </>
          )}
        </div>
      ) : (
        <Alert tone="info">{t("inventory.valuation.totalsNeedAnalytics")}</Alert>
      )}

      <Card title={t("inventory.valuation.byPart")}>
        {parts.isPending && <Spinner label={t("common.loading")} />}
        {parts.error && <Alert>{errorMessage(parts.error)}</Alert>}
        {parts.data && parts.data.items.length === 0 && <EmptyState title={t("inventory.valuation.empty")} />}
        {parts.data && parts.data.items.length > 0 && (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="whitespace-nowrap border-b border-line text-xs uppercase tracking-wide text-ink-2">
                <tr>
                  <th scope="col" className="py-2 pr-3 font-medium">{t("inventory.columns.partNumber")}</th>
                  <th scope="col" className="hidden py-2 pr-3 font-medium sm:table-cell">{t("inventory.columns.name")}</th>
                  <th scope="col" className="py-2 pr-3 text-right font-medium">{t("inventory.columns.onHand")}</th>
                  <th scope="col" className="hidden py-2 pr-3 text-right font-medium sm:table-cell">{t("inventory.columns.unitCost")}</th>
                  <th scope="col" className="py-2 pr-3 text-right font-medium">{t("inventory.columns.value")}</th>
                  {total !== null && <th scope="col" className="py-2 text-right font-medium">{t("inventory.columns.share")}</th>}
                </tr>
              </thead>
              <tbody className="divide-y divide-line">
                {parts.data.items.map((p) => (
                  <tr key={p.id}>
                    <td className="py-2 pr-3">
                      <Link to={`../${p.id}`} relative="path" className="font-mono font-medium text-accent hover:underline">{p.part_number}</Link>
                      <span className="ml-2"><StockBadge part={p} /></span>
                    </td>
                    <td className="hidden py-2 pr-3 sm:table-cell">{p.name}</td>
                    <td className="tabular py-2 pr-3 text-right">{fmt.number(p.quantity_on_hand)}</td>
                    <td className="tabular hidden py-2 pr-3 text-right sm:table-cell">{fmt.money(p.unit_cost)}</td>
                    <td className="tabular py-2 pr-3 text-right font-medium">{fmt.money(p.stock_value)}</td>
                    {total !== null && (
                      <td className="tabular py-2 text-right text-ink-2">
                        {total > 0 ? t("common.percent", { value: fmt.number((Number(p.stock_value) / total) * 100) }) : "—"}
                      </td>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
            <div className="mt-3">
              <Pagination total={parts.data.total} limit={PAGE_SIZE} offset={offset} onChange={setOffset} />
            </div>
          </div>
        )}
      </Card>
    </div>
  );
}
