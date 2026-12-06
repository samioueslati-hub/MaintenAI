import { QueryClient } from "@tanstack/react-query";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, vi } from "vitest";

import { clearSession } from "../api/client";
import { COMPANY_ID, VIEWER, company, context, json, renderApp, server, type Call } from "../test/harness";
import { countryName, timeZones } from "./timezones";

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  clearSession();
});

const user = () => userEvent.setup();
const ADMIN = ["company.manage", "company.view", "department.manage", "equipment.view"];
const PATH = `/c/${COMPANY_ID}/settings`;
const API = `/companies/${COMPANY_ID}`;

/** A company whose saved values follow successful PATCHes, as the API would. */
function backend(permissions = ADMIN, patch?: (call: Call) => Response) {
  let current = { ...company } as Record<string, unknown>;
  const api = server(permissions, {
    [`GET ${API}/context`]: () => json(200, { ...context(permissions), company: current }),
    [`GET ${API}`]: () => json(200, current),
    [`PATCH ${API}`]: (call) => {
      const failed = patch?.(call);
      if (failed) return failed;
      current = { ...current, ...(call.body as object) };
      return json(200, current);
    },
  });
  return api;
}

const nameField = () => screen.findByLabelText(/Nom de l'entreprise/);

describe("company settings", () => {
  test("is not reachable without company.manage (and the nav link is hidden)", async () => {
    backend(VIEWER);
    const router = renderApp(PATH);
    await waitFor(() => expect(router.state.location.pathname).toBe(`/c/${COMPANY_ID}`));
    expect(screen.queryByRole("link", { name: "Paramètres" })).not.toBeInTheDocument();
  });

  test("shows the current values and the read-only identity", async () => {
    backend();
    renderApp(PATH);
    expect(await nameField()).toHaveValue("Atelier Sfax");
    expect(screen.getByLabelText(/Pays/)).toHaveValue("TN");
    expect(screen.getByText("Tunisie")).toBeInTheDocument();
    expect(screen.getByLabelText(/Langue par défaut/)).toHaveValue("fr");
    expect(screen.getByLabelText(/Fuseau horaire/)).toHaveValue("Africa/Tunis");
    expect(screen.getByText("atelier-sfax")).toBeInTheDocument();
    expect(screen.getByText("Active")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Départements" })).toHaveAttribute("href", `/c/${COMPANY_ID}/equipment/departments`);
    expect(screen.getByRole("link", { name: "Catégories" })).toHaveAttribute("href", `/c/${COMPANY_ID}/equipment/categories`);
  });

  test("hides the departments/categories links without department.manage", async () => {
    backend(["company.manage", "company.view", "equipment.view"]);
    renderApp(PATH);
    await nameField();
    expect(screen.queryByRole("link", { name: "Départements" })).not.toBeInTheDocument();
  });

  test("falls back to the context's company when GET /companies/{id} is forbidden", async () => {
    server(["company.manage"], { [`GET ${API}`]: () => json(403, { code: "permission_denied" }) });
    renderApp(PATH);
    expect(await nameField()).toHaveValue("Atelier Sfax");
  });

  test("sends only the changed fields, without confirmation when the time zone is unchanged", async () => {
    const api = backend();
    const invalidate = vi.spyOn(QueryClient.prototype, "invalidateQueries");
    renderApp(PATH);
    const name = await nameField();
    await user().clear(name);
    await user().type(name, "Atelier Sousse");
    await user().selectOptions(screen.getByLabelText(/Langue par défaut/), "en");
    const contextCalls = api.find("GET", `${API}/context`).length;
    await user().click(screen.getByRole("button", { name: "Enregistrer" }));

    expect(await screen.findByText("Paramètres enregistrés.")).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(api.find("PATCH", API).map((c) => c.body)).toEqual([{ name: "Atelier Sousse", default_language: "en" }]);

    // The context and the company list are refreshed: the sidebar shows the new name without a reload.
    const keys = invalidate.mock.calls.map(([filters]) => JSON.stringify(filters?.queryKey));
    expect(keys).toEqual(expect.arrayContaining([JSON.stringify(["company-context", COMPANY_ID]), JSON.stringify(["my-companies"])]));
    await waitFor(() => expect(api.find("GET", `${API}/context`).length).toBeGreaterThan(contextCalls));
    expect((await screen.findAllByText("Atelier Sousse")).length).toBeGreaterThan(0);
    expect(await nameField()).toHaveValue("Atelier Sousse");
  });

  test("says when nothing changed and sends nothing", async () => {
    const api = backend();
    renderApp(PATH);
    await nameField();
    await user().click(screen.getByRole("button", { name: "Enregistrer" }));
    expect(await screen.findByText("Aucune modification à enregistrer.")).toBeInTheDocument();
    expect(api.find("PATCH", API)).toHaveLength(0);
  });

  test("rejects an empty name and an invalid country before calling the API", async () => {
    const api = backend();
    renderApp(PATH);
    const name = await nameField();
    await user().clear(name);
    const country = screen.getByLabelText(/Pays/);
    await user().clear(country);
    await user().type(country, "t1");
    expect(country).toHaveValue("T"); // letters only, upper-cased
    await user().click(screen.getByRole("button", { name: "Enregistrer" }));
    expect(await screen.findByText("Champ obligatoire.")).toBeInTheDocument();
    expect(screen.getByText(/code pays de deux lettres/)).toBeInTheDocument();
    expect(api.find("PATCH", API)).toHaveLength(0);
  });

  test("a time-zone change asks for confirmation first, and cancelling sends nothing", async () => {
    const api = backend();
    renderApp(PATH);
    await nameField();
    await user().selectOptions(screen.getByLabelText(/Fuseau horaire/), "Europe/Paris");
    await user().click(screen.getByRole("button", { name: "Enregistrer" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText(/de Africa\/Tunis à Europe\/Paris/)).toBeInTheDocument();
    expect(within(dialog).getByText(/échéances des ordres de travail/)).toBeInTheDocument();
    expect(within(dialog).getByText(/plans préventifs/)).toBeInTheDocument();
    expect(within(dialog).getByText(/tableau de bord/)).toBeInTheDocument();
    expect(api.find("PATCH", API)).toHaveLength(0);

    await user().click(within(dialog).getByRole("button", { name: "Annuler" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(api.find("PATCH", API)).toHaveLength(0);

    await user().click(screen.getByRole("button", { name: "Enregistrer" }));
    await user().click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Changer le fuseau" }));
    expect(await screen.findByText("Paramètres enregistrés.")).toBeInTheDocument();
    expect(api.find("PATCH", API).map((c) => c.body)).toEqual([{ timezone: "Europe/Paris" }]);
  });

  test("shows the API's invalid time zone on the field", async () => {
    backend(ADMIN, () => json(422, { code: "invalid_value", detail: "unknown time zone" }));
    renderApp(PATH);
    await nameField();
    await user().selectOptions(screen.getByLabelText(/Fuseau horaire/), "Europe/Paris");
    await user().click(screen.getByRole("button", { name: "Enregistrer" }));
    await user().click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Changer le fuseau" }));
    expect(await screen.findByText("Fuseau horaire inconnu du serveur.")).toBeInTheDocument();
    expect(screen.queryByText("Paramètres enregistrés.")).not.toBeInTheDocument();
  });

  test("shows API failures (permission denied, server error) and keeps the form", async () => {
    let status = 403;
    const api = backend(ADMIN, () => json(status, status === 403 ? { code: "permission_denied" } : {}));
    renderApp(PATH);
    const name = await nameField();
    await user().type(name, " 2");
    await user().click(screen.getByRole("button", { name: "Enregistrer" }));
    expect(await screen.findByText("Votre rôle ne permet pas cette action.")).toBeInTheDocument();
    expect(name).toHaveValue("Atelier Sfax 2");

    status = 500;
    await user().click(screen.getByRole("button", { name: "Enregistrer" }));
    await waitFor(() => expect(api.find("PATCH", API)).toHaveLength(2));
    expect(await screen.findByText("Une erreur est survenue. Réessayez.")).toBeInTheDocument();
  });

  test("ignores a second submit while saving", async () => {
    let release: () => void = () => undefined;
    const api = server(ADMIN, {
      [`GET ${API}`]: () => json(200, company),
      [`PATCH ${API}`]: () => new Promise<Response>((resolve) => {
        release = () => resolve(json(200, { ...company, name: "Atelier Sfax 2" }));
      }),
    });
    renderApp(PATH);
    const name = await nameField();
    await user().type(name, " 2");
    await user().click(screen.getByRole("button", { name: "Enregistrer" }));
    const busy = await screen.findByRole("button", { name: "Enregistrement…" });
    expect(busy).toBeDisabled();
    await user().click(busy);
    release();
    await screen.findByText("Paramètres enregistrés.");
    expect(api.find("PATCH", API)).toHaveLength(1);
  });
});

describe("time zone and country helpers", () => {
  test("always offers UTC and the current zone, sorted", () => {
    const zones = timeZones("Mars/Olympus");
    expect(zones).toContain("UTC");
    expect(zones).toContain("Mars/Olympus");
    expect([...zones].sort((a, b) => a.localeCompare(b))).toEqual(zones);
  });

  test("falls back to a short list without Intl.supportedValuesOf", () => {
    const original = (Intl as { supportedValuesOf?: unknown }).supportedValuesOf;
    (Intl as { supportedValuesOf?: unknown }).supportedValuesOf = undefined;
    try {
      expect(timeZones()).toContain("Africa/Tunis");
    } finally {
      (Intl as { supportedValuesOf?: unknown }).supportedValuesOf = original;
    }
  });

  test("names known countries only", () => {
    expect(countryName("TN")).toBe("Tunisie");
    expect(countryName("tn")).toBeNull();
    expect(countryName("ZZ")).toBeNull();
    expect(countryName("QQ")).toBeNull();
  });
});
