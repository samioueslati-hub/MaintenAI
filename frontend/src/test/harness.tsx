/** Test harness: the real app routes over a scripted fetch (no network). */
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import { RouterProvider, createMemoryRouter } from "react-router";
import { vi } from "vitest";

import { routes } from "../App";
import type { CompanyContext, Equipment, SparePart, StockTransaction } from "../api/types";
import { AuthProvider } from "../auth/AuthProvider";

export const json = (status: number, body: unknown) =>
  new Response(body === undefined ? null : JSON.stringify(body), {
    status, headers: { "Content-Type": "application/json" },
  });

const future = () => new Date(Date.now() + 15 * 60_000).toISOString();

export const COMPANY_ID = "11111111-1111-4111-8111-111111111111";

export const company = {
  id: COMPANY_ID, name: "Atelier Sfax", slug: "atelier-sfax", country: "TN", timezone: "Africa/Tunis",
  default_language: "fr", status: "active", created_at: "2026-01-01T00:00:00Z",
} as const;

export const user = { id: "u1", email: "a@example.com", full_name: "Amira Ben Salah", preferred_language: "fr",
  is_active: true, created_at: "2026-01-01T00:00:00Z" };

export const MANAGER = ["analytics.view", "equipment.view", "equipment.manage", "department.manage", "work_order.view"];
export const VIEWER = ["analytics.view", "equipment.view"];

export function context(permissions: string[]): CompanyContext {
  return { company, membership_id: "m1", role: { id: "r1", name: "Rôle", is_system: true }, permissions };
}

export function equipment(overrides: Partial<Equipment> = {}): Equipment {
  return {
    id: "e1", asset_code: "CMP-01", name: "Compresseur atelier", department: { id: "d1", name: "Atelier", archived: false },
    category: null, manufacturer: "Atlas", model: "GA30", serial_number: "SN-9", location: "Hall A",
    description: null, criticality: "high", status: "operational", installation_date: "2024-03-01",
    qr_token: "tok_ABCDEFGHIJKLMNOPQRSTUVWX", archived_at: null, document_count: 0,
    created_at: "2026-01-02T08:00:00Z", updated_at: "2026-01-02T08:00:00Z", ...overrides,
  };
}

export const STOCK_MANAGER = ["spare_part.view", "spare_part.manage", "inventory.transact", "analytics.view",
  "work_order.view", "report.export"];
export const STOCK_ADMIN = [...STOCK_MANAGER, "company.manage"];
export const STOCK_VIEWER = ["spare_part.view"];

export function part(overrides: Partial<SparePart> = {}): SparePart {
  return {
    id: "p1", part_number: "BRG-6205", name: "Roulement 6205", description: null, quantity_on_hand: 10,
    minimum_stock: 4, is_low_stock: false, unit_cost: "12.50", stock_value: "125.00", storage_location: "Rayon A2",
    allow_negative_stock: false, archived_at: null, created_at: "2026-01-02T08:00:00Z",
    updated_at: "2026-01-02T08:00:00Z", ...overrides,
  };
}

export function movement(overrides: Partial<StockTransaction> = {}): StockTransaction {
  return {
    id: "t1", spare_part_id: "p1", transaction_type: "receipt", quantity_change: 10, balance_after: 10,
    unit_cost: "11.00", work_order_id: null, intervention_part_id: null, note: null,
    created_by: { membership_id: "m1", full_name: "Amira Ben Salah" }, created_at: "2026-01-03T09:30:00Z", ...overrides,
  };
}

export interface Call {
  method: string;
  path: string;
  query: URLSearchParams;
  body: unknown;
}

type Handler = (call: Call) => Response | Promise<Response>;

/**
 * Routes "METHOD /path" (path without /api/v1 and query) to handlers. Session restore,
 * /me and the company context are answered by default; anything unrouted is a 404.
 */
export function server(permissions: string[], handlers: Record<string, Handler> = {}) {
  const calls: Call[] = [];
  const all: Record<string, Handler> = {
    "POST /auth/refresh": () => json(200, { access_token: "at", expires_at: future(), csrf_token: "cs" }),
    "GET /me": () => json(200, user),
    [`GET /companies/${COMPANY_ID}/context`]: () => json(200, context(permissions)),
    [`GET /companies/${COMPANY_ID}/departments`]: () => json(200, [
      { id: "d1", name: "Atelier", description: null, archived_at: null, created_at: "", updated_at: "", equipment_count: 3 },
    ]),
    [`GET /companies/${COMPANY_ID}/equipment-categories`]: () => json(200, [
      { id: "k1", name: "Compresseurs", description: null, archived_at: null, created_at: "", updated_at: "", equipment_count: 1 },
    ]),
    ...handlers,
  };
  const fetchMock = vi.fn(async (input: string, init: RequestInit = {}) => {
    const url = new URL(input, "http://localhost");
    const path = url.pathname.replace(/^\/api\/v1/, "");
    const method = (init.method ?? "GET").toUpperCase();
    let body: unknown = init.body;
    if (typeof init.body === "string") body = JSON.parse(init.body);
    const call = { method, path, query: url.searchParams, body };
    calls.push(call);
    const handler = all[`${method} ${path}`];
    return handler ? handler(call) : json(404, { code: "not_found", detail: "unrouted" });
  });
  vi.stubGlobal("fetch", fetchMock);
  document.cookie = "mai_csrf=cs; path=/";
  return {
    calls,
    fetchMock,
    find: (method: string, path: string) => calls.filter((c) => c.method === method && c.path === path),
  };
}

export function renderApp(path: string) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  render(
    <QueryClientProvider client={queryClient}>
      <AuthProvider><RouterProvider router={router} /></AuthProvider>
    </QueryClientProvider>,
  );
  return router;
}

export const eq = (suffix = "") => `/companies/${COMPANY_ID}/equipment${suffix}`;
export const appPath = (suffix = "") => `/c/${COMPANY_ID}/equipment${suffix}`;
export const sp = (suffix = "") => `/companies/${COMPANY_ID}/spare-parts${suffix}`;
export const invPath = (suffix = "") => `/c/${COMPANY_ID}/inventory${suffix}`;
