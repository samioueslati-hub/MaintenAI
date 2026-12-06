/** Input parsing for the inventory forms. The API validates again; these only give
 * immediate feedback and turn French-formatted input into API values. */

const MONEY = /^\d{1,10}([.,]\d{1,2})?$/;
const INTEGER = /^\d{1,7}$/;

export const MAX_QUANTITY = 1_000_000;

/** "12,5" -> "12.50"; null when invalid. */
export function parseMoney(raw: string): string | null {
  const value = raw.trim().replace(/\s/g, "");
  if (!MONEY.test(value)) return null;
  return Number(value.replace(",", ".")).toFixed(2);
}

/** A whole number from 0 (or 1) to 1,000,000; null when invalid. */
export function parseQuantity(raw: string, min = 0): number | null {
  const value = raw.trim().replace(/\s/g, "");
  if (!INTEGER.test(value)) return null;
  const n = Number(value);
  return n >= min && n <= MAX_QUANTITY ? n : null;
}

/** API decimals ("12.50") for an input field ("12,50"). */
export const moneyInput = (value: string) => Number(value).toFixed(2).replace(".", ",");

/** A signed quantity for display: +5, −3 (true minus sign). */
export const signed = (n: number) => (n > 0 ? `+${n}` : n < 0 ? `−${Math.abs(n)}` : "0");
