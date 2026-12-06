/** Dashboard periods: calendar dates the API reads in the company time zone. */

export type Preset = "7" | "30" | "90" | "mtd" | "custom";

export interface PeriodSelection {
  preset: Preset;
  from?: string;
  to?: string;
}

/** Today's date (YYYY-MM-DD) in the given IANA time zone. */
export function todayIn(timeZone: string, now: Date = new Date()): string {
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone, year: "numeric", month: "2-digit", day: "2-digit",
  }).formatToParts(now);
  const get = (type: string) => parts.find((p) => p.type === type)?.value ?? "";
  return `${get("year")}-${get("month")}-${get("day")}`;
}

export function addDays(isoDate: string, days: number): string {
  const [y, m, d] = isoDate.split("-").map(Number);
  const date = new Date(Date.UTC(y ?? 1970, (m ?? 1) - 1, (d ?? 1) + days));
  return date.toISOString().slice(0, 10);
}

/** The from/to query for a selection (undefined values let the API use its defaults). */
export function rangeFor(selection: PeriodSelection, timeZone: string, now: Date = new Date()):
  { from?: string; to?: string } {
  const today = todayIn(timeZone, now);
  switch (selection.preset) {
    case "7":
    case "30":
    case "90":
      return { from: addDays(today, -(Number(selection.preset) - 1)), to: today };
    case "mtd":
      return { from: `${today.slice(0, 8)}01`, to: today };
    case "custom":
      return { from: selection.from, to: selection.to };
  }
}

/** Client-side check mirroring the API (from <= to, at most 366 days). */
export function validRange(from?: string, to?: string): boolean {
  if (!from || !to) return false;
  if (from > to) return false;
  const span = (Date.parse(`${to}T00:00:00Z`) - Date.parse(`${from}T00:00:00Z`)) / 86_400_000 + 1;
  return span <= 366;
}
