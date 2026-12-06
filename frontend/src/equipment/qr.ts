/**
 * QR payloads produced by the API (docs/api-security.md §13):
 *   <MAINTENAI_FRONTEND_URL>/scan/<company_id>/<qr_token>
 *   MAINTENAI:EQ:<company_id>:<qr_token>          (no frontend URL configured)
 * The token is opaque; resolving it always goes through the API, which only answers for
 * members of that company with equipment.view.
 */

const TOKEN = /^[A-Za-z0-9_-]{16,64}$/;
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export interface QrTarget {
  companyId: string | null;
  token: string;
}

export function parseQrPayload(raw: string): QrTarget | null {
  const text = raw.trim();
  const plain = /^MAINTENAI:EQ:([^:]+):([^:]+)$/.exec(text);
  if (plain) {
    const [, companyId = "", token = ""] = plain;
    return UUID.test(companyId) && TOKEN.test(token) ? { companyId, token } : null;
  }
  try {
    const url = new URL(text);
    if (url.protocol !== "https:" && url.protocol !== "http:") return null;
    const parts = url.pathname.split("/").filter(Boolean);
    const at = parts.lastIndexOf("scan");
    if (at >= 0 && parts.length === at + 3) {
      const companyId = parts[at + 1] ?? "";
      const token = parts[at + 2] ?? "";
      if (UUID.test(companyId) && TOKEN.test(token)) return { companyId, token };
    }
    return null;
  } catch {
    /* not a URL */
  }
  // A bare token typed from a label.
  return TOKEN.test(text) ? { companyId: null, token: text } : null;
}
