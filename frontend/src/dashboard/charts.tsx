import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Bar, BarChart, CartesianGrid, LabelList, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

/**
 * Single-series horizontal bar chart (categorical slot 1). One series, so no legend:
 * the card title names it. Thin bars with rounded data-ends, recessive grid, a hover
 * tooltip per bar, selective direct labels (the value at the bar end), and a table view
 * so the numbers never depend on the chart alone.
 */
export interface BarDatum {
  label: string;
  value: number;
  /** Optional extra line in the tooltip and table. */
  note?: string;
}

function ChartTooltip({ active, payload, format, valueLabel }: {
  active?: boolean;
  payload?: { payload: BarDatum }[];
  format: (value: number) => string;
  valueLabel: string;
}) {
  const datum = payload?.[0]?.payload;
  if (!active || !datum) return null;
  return (
    <div className="rounded-md border border-line bg-surface px-2.5 py-1.5 text-xs shadow-sm">
      <p className="font-medium">{datum.label}</p>
      <p className="tabular text-ink-2">{valueLabel} : {format(datum.value)}</p>
      {datum.note && <p className="text-ink-2">{datum.note}</p>}
    </div>
  );
}

export function HorizontalBars({ data, categoryLabel, valueLabel, format = String, labelWidth = 120, valueWidth = 40 }: {
  data: BarDatum[];
  categoryLabel: string;
  valueLabel: string;
  format?: (value: number) => string;
  labelWidth?: number;
  /** Room right of the longest bar for its value label. */
  valueWidth?: number;
}) {
  const { t } = useTranslation();
  const [asTable, setAsTable] = useState(false);
  const height = Math.max(120, data.length * 36 + 24);

  return (
    <div>
      {asTable ? (
        <table className="w-full text-sm">
          <thead>
            <tr className="text-left text-xs text-ink-2">
              <th className="py-1 font-medium" scope="col">{categoryLabel}</th>
              <th className="py-1 text-right font-medium" scope="col">{valueLabel}</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-line">
            {data.map((d) => (
              <tr key={d.label}>
                <th scope="row" className="py-1.5 text-left font-normal">
                  {d.label}
                  {d.note && <span className="block text-xs text-ink-2">{d.note}</span>}
                </th>
                <td className="tabular py-1.5 text-right">{format(d.value)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <div style={{ height }} role="img" aria-label={`${valueLabel} : ${data.map((d) => `${d.label} ${format(d.value)}`).join(", ")}`}>
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={data} layout="vertical" margin={{ top: 4, right: valueWidth, bottom: 4, left: 0 }} barCategoryGap={10}>
              <CartesianGrid horizontal={false} stroke="var(--grid)" />
              <XAxis type="number" allowDecimals={false} tick={{ fill: "var(--ink-2)", fontSize: 12 }}
                axisLine={{ stroke: "var(--axis)" }} tickLine={false} />
              <YAxis type="category" dataKey="label" width={labelWidth} tick={{ fill: "var(--ink)", fontSize: 12 }}
                axisLine={{ stroke: "var(--axis)" }} tickLine={false} />
              <Tooltip cursor={{ fill: "var(--surface-2)" }} content={<ChartTooltip format={format} valueLabel={valueLabel} />} />
              <Bar dataKey="value" fill="var(--series-1)" radius={[0, 4, 4, 0]} maxBarSize={18} isAnimationActive={false}>
                <LabelList dataKey="value" position="right" formatter={(v: unknown) => format(Number(v))}
                  style={{ fill: "var(--ink-2)", fontSize: 12 }} />
              </Bar>
            </BarChart>
          </ResponsiveContainer>
        </div>
      )}
      <button type="button" onClick={() => setAsTable((v) => !v)}
        className="mt-2 text-xs text-ink-2 hover:text-ink hover:underline">
        {asTable ? t("dashboard.showChart") : t("dashboard.showTable")}
      </button>
    </div>
  );
}

/** A labelled 0–100 % meter (stat tile companion, not a chart). */
export function Meter({ value, label }: { value: number; label: string }) {
  const clamped = Math.max(0, Math.min(100, value));
  return (
    <div role="meter" aria-valuemin={0} aria-valuemax={100} aria-valuenow={clamped} aria-label={label}
      className="h-1.5 w-full overflow-hidden rounded-full bg-surface-2">
      <div className="h-full rounded-full bg-[var(--series-1)]" style={{ width: `${clamped}%` }} />
    </div>
  );
}
