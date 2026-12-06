/**
 * Early feedback on uploads, mirroring the API's rules (backend/app/core/file_types.py):
 * the API still checks the extension, the file signature and the size, so this is never
 * the security boundary.
 */

/** The API's default MAINTENAI_DOCUMENT_MAX_BYTES (25 MiB). The API does not publish its
 * configured value, so a server configured lower answers 413 and that is shown instead. */
export const MAX_DOCUMENT_BYTES = 25 * 1024 * 1024;

export const ALLOWED_EXTENSIONS = [
  "pdf", "png", "jpg", "jpeg", "webp", "txt", "csv", "doc", "docx", "xls", "xlsx",
] as const;

export const ACCEPT = ALLOWED_EXTENSIONS.map((e) => `.${e}`).join(",");

export type FileProblem = "empty" | "too_large" | "unsupported";

export function extensionOf(name: string): string {
  const dot = name.lastIndexOf(".");
  return dot > 0 ? name.slice(dot + 1).toLowerCase() : "";
}

export function checkFile(file: File): FileProblem | null {
  if (!(ALLOWED_EXTENSIONS as readonly string[]).includes(extensionOf(file.name))) return "unsupported";
  if (file.size === 0) return "empty";
  if (file.size > MAX_DOCUMENT_BYTES) return "too_large";
  return null;
}

const UNITS = ["o", "Ko", "Mo", "Go"];

export function formatBytes(bytes: number | null | undefined): string {
  if (bytes == null) return "—";
  let value = bytes;
  let unit = 0;
  while (value >= 1024 && unit < UNITS.length - 1) {
    value /= 1024;
    unit++;
  }
  return `${new Intl.NumberFormat("fr-FR", { maximumFractionDigits: unit ? 1 : 0 }).format(value)} ${UNITS[unit]}`;
}
