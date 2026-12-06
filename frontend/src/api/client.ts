/**
 * API client.
 *
 * - The access token lives only in memory (never localStorage); a reload restores the
 *   session through the HttpOnly refresh cookie.
 * - /auth/refresh and /auth/logout send X-CSRF-Token, read from the last token response
 *   or, after a reload, from the readable CSRF cookie.
 * - Refreshes are single-flight: concurrent 401s share one rotation. A 409
 *   refresh_conflict (another tab rotated first) is retried once with the new cookie.
 */

const BASE = "/api/v1";
const EARLY_REFRESH_MS = 30_000;

export interface Problem {
  status: number;
  code: string;
  detail: string;
  errors?: { loc?: (string | number)[]; msg: string; type?: string }[];
}

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly errors: Problem["errors"];

  constructor(problem: Problem) {
    super(problem.detail);
    this.status = problem.status;
    this.code = problem.code;
    this.errors = problem.errors;
  }
}

export interface TokenResponse {
  access_token: string;
  expires_at: string;
  csrf_token: string;
}

interface Session {
  token: string;
  expiresAt: number;
}

let session: Session | null = null;
let csrfToken: string | null = null;
let refreshing: Promise<boolean> | null = null;
let onSessionLost: (() => void) | null = null;

export function setSessionLostHandler(handler: (() => void) | null): void {
  onSessionLost = handler;
}

export function storeTokens(tokens: TokenResponse): void {
  session = { token: tokens.access_token, expiresAt: Date.parse(tokens.expires_at) };
  csrfToken = tokens.csrf_token;
}

export function clearSession(): void {
  session = null;
  csrfToken = null;
}

export function hasSession(): boolean {
  return session !== null;
}

function csrfFromCookie(): string | null {
  for (const part of document.cookie.split(";")) {
    const [name, ...rest] = part.trim().split("=");
    if (name === "__Host-mai_csrf" || name === "mai_csrf") return decodeURIComponent(rest.join("="));
  }
  return null;
}

async function toError(response: Response): Promise<ApiError> {
  let body: Partial<Problem> = {};
  try {
    body = (await response.json()) as Partial<Problem>;
  } catch {
    /* not JSON (e.g. proxy error page) */
  }
  return new ApiError({
    status: response.status,
    code: body.code ?? (response.status >= 500 ? "server_error" : "http_error"),
    detail: body.detail ?? response.statusText,
    errors: body.errors,
  });
}

async function rotate(): Promise<boolean> {
  for (let attempt = 0; attempt < 2; attempt++) {
    const csrf = attempt === 0 ? (csrfToken ?? csrfFromCookie()) : csrfFromCookie();
    if (!csrf) return false;
    const response = await fetch(`${BASE}/auth/refresh`, {
      method: "POST",
      credentials: "same-origin",
      headers: { "X-CSRF-Token": csrf },
    });
    if (response.ok) {
      storeTokens((await response.json()) as TokenResponse);
      return true;
    }
    if (response.status !== 409) break; // 409 refresh_conflict: another tab won; retry once
  }
  clearSession();
  return false;
}

/** Restores or renews the session from the refresh cookie. Never throws. */
export function refreshSession(): Promise<boolean> {
  refreshing ??= rotate()
    .catch(() => false)
    .finally(() => {
      refreshing = null;
    });
  return refreshing;
}

async function bearer(): Promise<string | null> {
  if (session && session.expiresAt - Date.now() < EARLY_REFRESH_MS) await refreshSession();
  return session?.token ?? null;
}

export interface RequestOptions {
  method?: string;
  body?: unknown;
  query?: Record<string, string | number | boolean | null | undefined>;
  signal?: AbortSignal;
  auth?: boolean;
}

function url(path: string, query?: RequestOptions["query"]): string {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query ?? {})) {
    if (value !== undefined && value !== null && value !== "") params.set(key, String(value));
  }
  const qs = params.toString();
  return `${BASE}${path}${qs ? `?${qs}` : ""}`;
}

/** Sends a request; on 401 renews the session once and retries. */
export async function send(path: string, options: RequestOptions = {}): Promise<Response> {
  const { method = "GET", body, query, signal, auth = true } = options;
  const attempt = async (): Promise<Response> => {
    const headers: Record<string, string> = { Accept: "application/json" };
    const multipart = body instanceof FormData;
    // The browser sets the multipart boundary itself.
    if (body !== undefined && !multipart) headers["Content-Type"] = "application/json";
    if (auth) {
      const token = await bearer();
      if (token) headers.Authorization = `Bearer ${token}`;
    }
    return fetch(url(path, query), {
      method,
      headers,
      body: body === undefined ? undefined : multipart ? body : JSON.stringify(body),
      credentials: "same-origin",
      signal,
    });
  };
  let response = await attempt();
  if (response.status === 401 && auth) {
    if (await refreshSession()) {
      response = await attempt();
    }
    if (response.status === 401) {
      clearSession();
      onSessionLost?.();
    }
  }
  if (!response.ok) throw await toError(response);
  return response;
}

export async function api<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const response = await send(path, options);
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

/** An authenticated binary resource (e.g. a QR image) for display through an object URL. */
export async function fetchBlob(path: string, query?: RequestOptions["query"], signal?: AbortSignal): Promise<Blob> {
  const response = await send(path, { query, signal });
  return response.blob();
}

/** Downloads an authenticated file (CSV exports need the bearer token, so no plain link). */
export async function download(path: string, query?: RequestOptions["query"]): Promise<void> {
  const response = await send(path, { query });
  const disposition = response.headers.get("Content-Disposition") ?? "";
  const name = /filename="([^"]+)"/.exec(disposition)?.[1] ?? "export.csv";
  const blob = await response.blob();
  const href = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = href;
  link.download = name;
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(href), 1000);
}

export async function logoutRequest(): Promise<void> {
  const csrf = csrfToken ?? csrfFromCookie();
  const headers: Record<string, string> = {};
  if (csrf) headers["X-CSRF-Token"] = csrf;
  if (session) headers.Authorization = `Bearer ${session.token}`;
  try {
    await fetch(`${BASE}/auth/logout`, { method: "POST", headers, credentials: "same-origin" });
  } finally {
    clearSession();
  }
}
