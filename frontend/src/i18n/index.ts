import i18n from "i18next";
import { initReactI18next } from "react-i18next";

import { ApiError } from "../api/client";
import fr from "./fr";

export const LOCALE = "fr-FR";

void i18n.use(initReactI18next).init({
  lng: "fr",
  fallbackLng: "fr",
  resources: { fr: { translation: fr } },
  interpolation: { escapeValue: false }, // React escapes
  returnNull: false,
});

/** A user-facing message for an API error code (falls back to a generic message). */
export function errorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    for (const item of error.errors ?? []) {
      const field = item.loc?.[item.loc.length - 1];
      if (typeof field === "string" && i18n.exists(`errors.field.${field}`)) return i18n.t(`errors.field.${field}`);
    }
    const key = error.code === "too_many_requests" || error.status === 429 ? "rate_limited" : error.code;
    if (i18n.exists(`errors.${key}`)) return i18n.t(`errors.${key}`);
    if (error.status === 401) return i18n.t("errors.invalid_credentials");
    if (error.status === 422) return i18n.t("errors.validation_error");
    return i18n.t("errors.generic");
  }
  if (error instanceof TypeError) return i18n.t("errors.network");
  return i18n.t("errors.generic");
}

const numberFormat = new Intl.NumberFormat(LOCALE, { maximumFractionDigits: 1 });
const moneyFormat = new Intl.NumberFormat(LOCALE, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const dateFormat = new Intl.DateTimeFormat(LOCALE, { day: "numeric", month: "short", year: "numeric" });

export const fmt = {
  number: (value: number | null | undefined) => (value == null ? "—" : numberFormat.format(value)),
  /** Amounts in the company's currency (the API has no currency field yet). */
  money: (value: string | number) => moneyFormat.format(Number(value)),
  /** A calendar date (YYYY-MM-DD) without time-zone shifting. */
  date: (iso: string) => {
    const [y, m, d] = iso.split("-").map(Number);
    return dateFormat.format(new Date(y ?? 1970, (m ?? 1) - 1, d ?? 1));
  },
  time: (iso: string, timeZone?: string) =>
    new Intl.DateTimeFormat(LOCALE, { hour: "2-digit", minute: "2-digit", timeZone }).format(new Date(iso)),
  /** The calendar day of a timestamp, as seen in the given (company) time zone. */
  day: (iso: string, timeZone: string) =>
    new Intl.DateTimeFormat(LOCALE, { day: "numeric", month: "short", year: "numeric", timeZone }).format(new Date(iso)),
  /** Day and time of a timestamp in the given (company) time zone. */
  dateTime: (iso: string, timeZone: string) => `${fmt.day(iso, timeZone)} ${fmt.time(iso, timeZone)}`,
};

export default i18n;
