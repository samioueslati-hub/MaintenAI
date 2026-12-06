/** IANA time zones offered in the settings. The API (database trigger) validates the value. */
const FALLBACK = [
  "UTC", "Africa/Tunis", "Africa/Algiers", "Africa/Casablanca", "Africa/Cairo", "Africa/Tripoli",
  "Europe/Paris", "Europe/London", "Europe/Berlin", "Europe/Madrid", "Europe/Rome", "Europe/Istanbul",
  "Asia/Dubai", "Asia/Riyadh", "America/New_York", "America/Montreal",
];

type IntlWithValues = typeof Intl & { supportedValuesOf?: (key: "timeZone") => string[] };

/** The browser's list (`Intl.supportedValuesOf`), else a short list; `current` is always included. */
export function timeZones(current?: string): string[] {
  let zones: string[] = [];
  try {
    zones = (Intl as IntlWithValues).supportedValuesOf?.("timeZone") ?? [];
  } catch {
    zones = [];
  }
  const all = new Set(zones.length ? zones : FALLBACK);
  all.add("UTC"); // not listed by every browser, valid everywhere
  if (current) all.add(current);
  return [...all].sort((a, b) => a.localeCompare(b));
}

/** Country name in French for an ISO 3166-1 alpha-2 code, or null when unknown. */
export function countryName(code: string): string | null {
  if (!/^[A-Z]{2}$/.test(code)) return null;
  try {
    const name = new Intl.DisplayNames(["fr"], { type: "region", fallback: "none" }).of(code);
    return name && name !== code && code !== "ZZ" ? name : null; // ZZ is CLDR's "unknown region"
  } catch {
    return null;
  }
}
