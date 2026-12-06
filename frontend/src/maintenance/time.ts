/**
 * Wall-clock times in the company's time zone. Due dates and intervention times are typed
 * as local times of the company (not of the browser) and sent to the API as UTC instants.
 */

import { addDays } from "../dashboard/period";

const PARTS = (timeZone: string) => new Intl.DateTimeFormat("en-US", {
  timeZone, hourCycle: "h23", year: "numeric", month: "2-digit", day: "2-digit",
  hour: "2-digit", minute: "2-digit", second: "2-digit",
});

function wall(instant: Date, timeZone: string) {
  const parts = Object.fromEntries(PARTS(timeZone).formatToParts(instant).map((p) => [p.type, p.value]));
  return {
    year: Number(parts.year), month: Number(parts.month), day: Number(parts.day),
    hour: Number(parts.hour) % 24, minute: Number(parts.minute), second: Number(parts.second),
  };
}

/** Milliseconds the zone is ahead of UTC at that instant. */
function offset(instant: Date, timeZone: string): number {
  const w = wall(instant, timeZone);
  return Date.UTC(w.year, w.month - 1, w.day, w.hour, w.minute, w.second) - Math.floor(instant.getTime() / 1000) * 1000;
}

const pad = (n: number) => String(n).padStart(2, "0");

/** "YYYY-MM-DDTHH:mm" (an <input type="datetime-local"> value) in `timeZone` -> ISO UTC instant. */
export function zonedToIso(local: string, timeZone: string): string | null {
  const match = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})$/.exec(local);
  if (!match) return null;
  const [, y, mo, d, h, mi] = match.map(Number) as [number, number, number, number, number, number];
  const guess = Date.UTC(y, mo - 1, d, h, mi);
  let result = guess - offset(new Date(guess), timeZone);
  const second = offset(new Date(result), timeZone); // daylight-saving boundary: settle on the real offset
  result = guess - second;
  return new Date(result).toISOString();
}

/** ISO instant -> "YYYY-MM-DDTHH:mm" as seen in `timeZone` (for editing). */
export function isoToZoned(iso: string, timeZone: string): string {
  const w = wall(new Date(iso), timeZone);
  return `${w.year}-${pad(w.month)}-${pad(w.day)}T${pad(w.hour)}:${pad(w.minute)}`;
}

/** The current wall-clock time in `timeZone`, as a datetime-local value. */
export function nowZoned(timeZone: string, now: Date = new Date()): string {
  return isoToZoned(now.toISOString(), timeZone);
}

/** End of a calendar day (23:59) in `timeZone`, for due dates typed as a date. */
export function endOfDayIso(date: string, timeZone: string): string | null {
  return /^\d{4}-\d{2}-\d{2}$/.test(date) ? zonedToIso(`${date}T23:59`, timeZone) : null;
}

/**
 * The calendar day a deadline falls on in `timeZone`. A deadline at 00:00 is the exclusive end of the
 * previous day (how the API stores the due date of generated preventive work orders).
 */
export function dueDay(iso: string, timeZone: string): string {
  const local = isoToZoned(iso, timeZone);
  return local.endsWith("T00:00") ? addDays(local.slice(0, 10), -1) : local.slice(0, 10);
}

/** Whether a deadline is the end of a day (23:59 or 00:00), so the date alone describes it. */
export function isEndOfDay(iso: string, timeZone: string): boolean {
  const time = isoToZoned(iso, timeZone).slice(11);
  return time === "00:00" || time === "23:59";
}
