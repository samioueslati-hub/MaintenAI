import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { RouterProvider, createMemoryRouter } from "react-router";
import { afterEach, beforeEach, vi } from "vitest";

import { clearSession } from "./api/client";
import type { CompanyContext, Dashboard } from "./api/types";
import { routes } from "./App";
import { AuthProvider } from "./auth/AuthProvider";

const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
const future = () => new Date(Date.now() + 15 * 60_000).toISOString();

const company = {
  id: "c1", name: "Atelier Sfax", slug: "atelier-sfax", country: "TN", timezone: "Africa/Tunis",
  default_language: "fr", status: "active", created_at: "2026-01-01T00:00:00Z",
} as const;
const user = { id: "u1", email: "a@example.test", full_name: "Amira Ben Salah", preferred_language: "fr",
  is_active: true, created_at: "2026-01-01T00:00:00Z" };

function context(permissions: string[]): CompanyContext {
  return { company, membership_id: "m1", role: { id: "r1", name: "Responsable maintenance", is_system: true }, permissions };
}

const dashboard: Dashboard = {
  generated_at: "2026-12-06T10:00:00Z",
  period: { from: "2026-11-07", to: "2026-12-06", timezone: "Africa/Tunis", starts_at: "", ends_at: "" },
  work_orders: { open_by_status: { pending: 2, assigned: 1, in_progress: 3, on_hold: 0 }, open_total: 6, overdue: 2,
    created: 9, completed: 4, cancelled: 1 },
  requests: { awaiting_review: 3, approved_not_converted: 1, created: 5 },
  preventive: { plans_overdue: 1, plans_due_next_7_days: 2, open_overdue: 0, due: 4, completed_on_time: 3,
    compliance_percent: 75 },
  reliability: { corrective_created: 5, corrective_completed: 4, mttr_hours: 3.5, mean_response_hours: 1.2,
    downtime_hours: 10, unplanned_downtime_hours: 8, availability_percent: 98.6, mtbf_hours: 140,
    active_equipment: 12 },
  costs: { interventions: 7, labor_minutes: 600, labor_cost: "400.00", other_cost: "50.00", parts_cost: "120.00",
    total_cost: "570.00" },
  inventory: { active_parts: 40, low_stock: 3, stock_value: "12500.00" },
  top_equipment: [{ id: "e1", asset_code: "CMP-01", name: "Compresseur", corrective_work_orders: 3, downtime_hours: 6 }],
  technicians: [{ technician: { membership_id: "m2", full_name: "Youssef Trabelsi" }, open_assigned: 2, completed: 3,
    labor_minutes: 420 }],
};

let fetchMock: ReturnType<typeof vi.fn>;

function respond(handlers: Record<string, () => Response>) {
  fetchMock.mockImplementation((input: string) => {
    const path = input.replace(/\?.*$/, "");
    const handler = handlers[path];
    return Promise.resolve(handler ? handler() : json(404, { code: "not_found", detail: "x" }));
  });
}

function renderAt(path: string) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  render(
    <QueryClientProvider client={queryClient}>
      <AuthProvider><RouterProvider router={router} /></AuthProvider>
    </QueryClientProvider>,
  );
  return router;
}

beforeEach(() => {
  fetchMock = vi.fn();
  vi.stubGlobal("fetch", fetchMock);
  clearSession();
});
afterEach(() => vi.unstubAllGlobals());

test("signed-out visitors are sent to the login page, then into their company", async () => {
  localStorage.setItem("maintenai.lastCompany", "c1");
  respond({
    "/api/v1/auth/login": () => json(200, { access_token: "at", expires_at: future(), csrf_token: "cs", user }),
    "/api/v1/companies/c1/context": () => json(200, context(["analytics.view"])),
    "/api/v1/companies/c1/dashboard": () => json(200, dashboard),
  });
  const router = renderAt("/");
  expect(await screen.findByRole("heading", { name: "Connexion" })).toBeInTheDocument();

  await userEvent.type(screen.getByLabelText("Adresse e-mail"), "a@example.test");
  await userEvent.type(screen.getByLabelText("Mot de passe"), "correct horse battery");
  await userEvent.click(screen.getByRole("button", { name: "Se connecter" }));

  expect(await screen.findByRole("heading", { name: "Tableau de bord" }, { timeout: 5000 })).toBeInTheDocument();
  expect(router.state.location.pathname).toBe("/c/c1");
  const login = fetchMock.mock.calls.find(([url]) => url === "/api/v1/auth/login");
  expect(JSON.parse((login?.[1] as RequestInit).body as string)).toEqual({
    email: "a@example.test", password: "correct horse battery" });
});

test("wrong credentials show the generic message", async () => {
  respond({ "/api/v1/auth/login": () => json(401, { code: "invalid_credentials", detail: "x" }) });
  renderAt("/login");
  await userEvent.type(await screen.findByLabelText("Adresse e-mail"), "a@example.test");
  await userEvent.type(screen.getByLabelText("Mot de passe"), "nope");
  await userEvent.click(screen.getByRole("button", { name: "Se connecter" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Adresse e-mail ou mot de passe incorrect.");
});

async function signedIn(permissions: string[], path = "/c/c1") {
  document.cookie = "mai_csrf=cs; path=/";
  respond({
    "/api/v1/auth/refresh": () => json(200, { access_token: "at", expires_at: future(), csrf_token: "cs" }),
    "/api/v1/me": () => json(200, user),
    "/api/v1/companies/c1/context": () => json(200, context(permissions)),
    "/api/v1/companies/c1/dashboard": () => json(200, dashboard),
  });
  return renderAt(path);
}

test("the session is restored from the refresh cookie and the dashboard shows the KPIs", async () => {
  await signedIn(["analytics.view", "report.export", "work_order.view", "spare_part.view", "equipment.view"]);
  expect(await screen.findByText("Atelier Sfax", { selector: "p" })).toBeInTheDocument();
  expect(await screen.findByRole("heading", { name: "Tableau de bord" }, { timeout: 5000 })).toBeInTheDocument();
  expect(await screen.findByText("2 en retard")).toBeInTheDocument(); // overdue: icon + label
  expect(screen.getByText("3 sur 4 réalisés à temps")).toBeInTheDocument();
  expect(screen.getByText("Youssef Trabelsi")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /Ordres de travail/ })).toBeInTheDocument(); // export
  expect(screen.getByRole("button", { name: /Stock des pièces/ })).toBeInTheDocument();
  // Navigation is filtered by permission.
  const nav = screen.getByRole("navigation", { name: "Navigation principale" });
  expect(nav).toHaveTextContent("Équipements");
  expect(nav).not.toHaveTextContent("Paramètres");
});

test("roles without analytics.view land on their first module, without exports", async () => {
  const router = await signedIn(["equipment.view", "work_order.view"]);
  expect(await screen.findByRole("heading", { name: "Bientôt disponible" })).toBeInTheDocument();
  expect(router.state.location.pathname).toBe("/c/c1/equipment");
  expect(screen.queryByRole("button", { name: /Ordres de travail/ })).not.toBeInTheDocument();
});

test("a company the user cannot access shows the API's refusal", async () => {
  document.cookie = "mai_csrf=cs; path=/";
  respond({
    "/api/v1/auth/refresh": () => json(200, { access_token: "at", expires_at: future(), csrf_token: "cs" }),
    "/api/v1/me": () => json(200, user),
    "/api/v1/companies/c9/context": () => json(403, { code: "company_access_denied", detail: "x" }),
  });
  renderAt("/c/c9");
  expect(await screen.findByRole("alert")).toHaveTextContent("Vous n'avez pas accès à cette entreprise.");
  await waitFor(() => expect(fetchMock.mock.calls.some(([u]) => String(u).includes("/dashboard"))).toBe(false));
});
