import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, vi } from "vitest";

import { clearSession } from "../api/client";
import type { Equipment } from "../api/types";
import { COMPANY_ID, MANAGER, VIEWER, appPath, eq, equipment, json, renderApp, server } from "../test/harness";

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  clearSession();
});

const page = (items: Equipment[], total = items.length) => json(200, { items, total, limit: 25, offset: 0 });
const user = () => userEvent.setup({ applyAccept: false });

describe("equipment overview", () => {
  test("lists equipment with status and criticality, and filters through the API", async () => {
    const api = server(MANAGER, {
      [`GET ${eq()}`]: ({ query }) => page(query.get("status") === "out_of_service"
        ? [equipment({ id: "e2", asset_code: "PRS-03", name: "Presse", status: "out_of_service", criticality: "critical" })]
        : [equipment()], query.get("status") ? 1 : 30),
    });
    renderApp(appPath());

    const table = await screen.findByRole("table");
    expect(within(table).getByRole("link", { name: "CMP-01" })).toBeInTheDocument();
    expect(within(table).getByText("En service")).toBeInTheDocument();
    expect(within(table).getByText("Élevée")).toBeInTheDocument();
    expect(screen.getByText("30 équipement(s)")).toBeInTheDocument();

    await user().selectOptions(screen.getByLabelText("Statut"), "out_of_service");
    expect(await within(screen.getByRole("table")).findByText("PRS-03")).toBeInTheDocument();
    expect(within(screen.getByRole("table")).getByText("Hors service")).toBeInTheDocument();
    expect(within(screen.getByRole("table")).getByText("Critique")).toBeInTheDocument();
    expect(api.find("GET", eq()).at(-1)?.query.get("status")).toBe("out_of_service");
  });

  test("search is debounced and pagination requests the next page", async () => {
    const api = server(MANAGER, {
      [`GET ${eq()}`]: ({ query }) => json(200, {
        items: [equipment({ id: `e${query.get("offset") ?? 0}` })], total: 60, limit: 25,
        offset: Number(query.get("offset") ?? 0),
      }),
    });
    renderApp(appPath());
    await screen.findByRole("table");

    await user().type(screen.getByLabelText("Rechercher"), "compresseur");
    await waitFor(() => expect(api.find("GET", eq()).at(-1)?.query.get("search")).toBe("compresseur"));
    const searches = api.find("GET", eq()).filter((c) => c.query.get("search"));
    expect(searches.length).toBe(1); // one request for the whole word

    await user().click(screen.getByRole("button", { name: "Suivant" }));
    await waitFor(() => expect(api.find("GET", eq()).at(-1)?.query.get("offset")).toBe("25"));
    expect(api.find("GET", eq()).at(-1)?.query.get("search")).toBe("compresseur");
    expect(screen.getByText("Page 2 / 3")).toBeInTheDocument();
  });

  test("empty register and no-match states", async () => {
    server(MANAGER, { [`GET ${eq()}`]: ({ query }) => page([], query.get("criticality") ? 0 : 0) });
    renderApp(appPath());
    expect(await screen.findByText("Aucun équipement actif")).toBeInTheDocument();
    expect(screen.getAllByRole("link", { name: /Nouvel équipement/ }).length).toBeGreaterThan(0);
    await user().selectOptions(screen.getByLabelText("Criticité"), "critical");
    expect(await screen.findByText("Aucun équipement ne correspond aux filtres")).toBeInTheDocument();
  });

  test("a failed request shows the error and can be retried", async () => {
    let fail = true;
    server(MANAGER, {
      [`GET ${eq()}`]: () => (fail ? json(500, { code: "internal_error", detail: "x" }) : page([equipment()])),
    });
    renderApp(appPath());
    expect(await screen.findByRole("alert")).toHaveTextContent("Une erreur est survenue");
    fail = false;
    await user().click(screen.getByRole("button", { name: "Réessayer" }));
    expect(await screen.findByRole("table")).toBeInTheDocument();
  });
});

describe("registration and editing", () => {
  test("validates locally, then creates and opens the new equipment", async () => {
    const created = equipment({ id: "new1", asset_code: "CNV-02", name: "Convoyeur" });
    const api = server(MANAGER, {
      [`POST ${eq()}`]: () => json(201, created),
      [`GET ${eq("/new1")}`]: () => json(200, created),
    });
    const router = renderApp(appPath("/new"));
    const u = user();
    await screen.findByRole("heading", { name: "Nouvel équipement" });

    await u.type(screen.getByLabelText(/Code équipement/), "bad code!");
    await u.click(screen.getByRole("button", { name: "Enregistrer l'équipement" }));
    expect(screen.getByText(/Lettres, chiffres et \. _ \/ - uniquement, en commençant/)).toBeInTheDocument();
    expect(screen.getAllByText("Champ obligatoire.")).toHaveLength(1); // name
    expect(api.find("POST", eq())).toHaveLength(0);

    await u.clear(screen.getByLabelText(/Code équipement/));
    await u.type(screen.getByLabelText(/Code équipement/), "CNV-02");
    await u.type(screen.getByLabelText(/^Désignation/), "Convoyeur");
    await u.selectOptions(screen.getByLabelText("Département"), "d1");
    await u.selectOptions(screen.getByLabelText("Criticité"), "critical");
    await u.click(screen.getByRole("button", { name: "Enregistrer l'équipement" }));

    await waitFor(() => expect(router.state.location.pathname).toBe(appPath("/new1")));
    expect(api.find("POST", eq())[0]?.body).toEqual({
      asset_code: "CNV-02", name: "Convoyeur", department_id: "d1", category_id: null, manufacturer: null,
      model: null, serial_number: null, location: null, description: null, criticality: "critical",
      status: "operational", installation_date: null,
    });
    expect(await screen.findByText("Équipement CNV-02 enregistré.")).toBeInTheDocument();
  });

  test("a duplicate asset code from the API is shown on the field", async () => {
    server(MANAGER, {
      [`POST ${eq()}`]: () => json(409, { code: "asset_code_taken", detail: "x" }),
    });
    renderApp(appPath("/new"));
    const u = user();
    await u.type(await screen.findByLabelText(/Code équipement/), "CMP-01");
    await u.type(screen.getByLabelText(/^Désignation/), "Doublon");
    await u.click(screen.getByRole("button", { name: "Enregistrer l'équipement" }));
    expect(await screen.findByText("Ce code équipement est déjà utilisé.")).toBeInTheDocument();
    expect(screen.getByLabelText(/Code équipement/)).toHaveAttribute("aria-invalid", "true");
  });

  test("editing sends only the changed fields", async () => {
    const current = equipment();
    const api = server(MANAGER, {
      [`GET ${eq("/e1")}`]: () => json(200, current),
      [`PATCH ${eq("/e1")}`]: ({ body }) => json(200, { ...current, ...(body as object) }),
    });
    const router = renderApp(appPath("/e1/edit"));
    const u = user();
    const location = await screen.findByLabelText("Emplacement");
    await u.clear(location);
    await u.type(location, "Hall B");
    await u.clear(screen.getByLabelText("Modèle"));
    await u.selectOptions(screen.getByLabelText("Statut"), "maintenance");
    await u.click(screen.getByRole("button", { name: "Enregistrer" }));

    await waitFor(() => expect(router.state.location.pathname).toBe(appPath("/e1")));
    expect(api.find("PATCH", eq("/e1"))[0]?.body).toEqual({ location: "Hall B", model: null, status: "maintenance" });
  });

  test("archived equipment cannot be edited until restored", async () => {
    server(MANAGER, { [`GET ${eq("/e1")}`]: () => json(200, equipment({ archived_at: "2026-02-01T00:00:00Z" })) });
    renderApp(appPath("/e1/edit"));
    expect(await screen.findByText(/restaurez-le pour le modifier/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Enregistrer" })).not.toBeInTheDocument();
  });

  test("archive asks for confirmation, then calls the API", async () => {
    const api = server(MANAGER, {
      [`GET ${eq("/e1")}`]: () => json(200, equipment()),
      [`POST ${eq("/e1/archive")}`]: () => json(200, equipment({ archived_at: "2026-02-01T00:00:00Z" })),
    });
    renderApp(appPath("/e1"));
    const u = user();
    await u.click(await screen.findByRole("button", { name: "Archiver" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText(/n'est jamais supprimé/)).toBeInTheDocument();
    await u.click(within(dialog).getByRole("button", { name: "Archiver" }));
    await waitFor(() => expect(api.find("POST", eq("/e1/archive"))).toHaveLength(1));
    expect(await screen.findByText("Équipement archivé.")).toBeInTheDocument();
  });
});

describe("permission restrictions (UI only; the API enforces)", () => {
  test("a viewer sees no write actions", async () => {
    server(VIEWER, {
      [`GET ${eq()}`]: () => page([equipment()]),
      [`GET ${eq("/e1")}`]: () => json(200, equipment({ document_count: 1 })),
      [`GET ${eq("/e1/documents")}`]: () => json(200, [{ id: "doc1", equipment_id: "e1", file_name: "manuel.pdf",
        content_type: "application/pdf", size_bytes: 2048, document_type: "manual", uploaded_by_membership_id: null,
        created_at: "2026-01-03T00:00:00Z", updated_at: "2026-01-03T00:00:00Z" }]),
    });
    const router = renderApp(appPath());
    await screen.findByRole("table");
    expect(screen.queryByRole("link", { name: /Nouvel équipement/ })).not.toBeInTheDocument();

    await user().click(screen.getByRole("link", { name: "CMP-01" }));
    await screen.findByRole("heading", { name: /CMP-01/ });
    expect(screen.queryByRole("link", { name: "Modifier" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Archiver" })).not.toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "Historique" })).not.toBeInTheDocument(); // needs work_order.view

    await user().click(screen.getByRole("tab", { name: /Documents/ }));
    expect(await screen.findByText("manuel.pdf")).toBeInTheDocument();
    expect(screen.queryByText("Ajouter un document", { selector: "p" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Supprimer/ })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Télécharger manuel.pdf/ })).toBeInTheDocument();

    await user().click(screen.getByRole("tab", { name: "QR code" }));
    expect(screen.queryByRole("button", { name: /Régénérer/ })).not.toBeInTheDocument();
    void router;
  });

  test("opening a manage-only page without the permission leaves it", async () => {
    server(VIEWER, { [`GET /companies/${COMPANY_ID}/dashboard`]: () => json(500, { code: "x" }) });
    const router = renderApp(appPath("/new"));
    await waitFor(() => expect(router.state.location.pathname).toBe(`/c/${COMPANY_ID}`));
  });

  test("an API refusal is reported even when the UI allowed the action", async () => {
    server(MANAGER, {
      [`GET ${eq("/e1")}`]: () => json(200, equipment()),
      [`POST ${eq("/e1/archive")}`]: () => json(403, { code: "permission_denied", detail: "x" }),
    });
    renderApp(appPath("/e1"));
    const u = user();
    await u.click(await screen.findByRole("button", { name: "Archiver" }));
    await u.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Archiver" }));
    expect(await within(screen.getByRole("dialog")).findByRole("alert"))
      .toHaveTextContent("Votre rôle ne permet pas cette action.");
  });
});

describe("departments and categories", () => {
  test("creates a department and shows API conflicts", async () => {
    let calls = 0;
    const api = server(MANAGER, {
      [`POST /companies/${COMPANY_ID}/departments`]: () => (++calls === 1
        ? json(409, { code: "department_name_taken", detail: "x" })
        : json(201, { id: "d2", name: "Maintenance", description: null, archived_at: null, created_at: "", updated_at: "" })),
    });
    renderApp(appPath("/departments"));
    const u = user();
    await u.click(await screen.findByRole("button", { name: /Nouveau département/ }));
    const dialog = await screen.findByRole("dialog");
    await u.type(within(dialog).getByLabelText(/Nom/), "Maintenance");
    await u.click(within(dialog).getByRole("button", { name: "Enregistrer" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("Un département actif porte déjà ce nom.");
    await u.type(within(dialog).getByLabelText(/Nom/), "{Enter}"); // Enter submits the dialog's form
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(api.find("POST", `/companies/${COMPANY_ID}/departments`)[1]?.body)
      .toEqual({ name: "Maintenance", description: null });
  });

  test("categories are read-only without equipment.manage; archive refusal is explained", async () => {
    server(["equipment.view", "department.manage"], {
      [`POST /companies/${COMPANY_ID}/departments/d1/archive`]: () => json(409, { code: "department_in_use", detail: "x" }),
    });
    const router = renderApp(appPath("/categories"));
    expect(await screen.findByText("Compresseurs")).toBeInTheDocument();
    expect(screen.getByText(/Lecture seule/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Nouvelle catégorie/ })).not.toBeInTheDocument();

    await router.navigate(appPath("/departments"));
    const u = user();
    await u.click(await screen.findByRole("button", { name: "Archiver Atelier" }));
    await u.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Archiver" }));
    expect(await within(screen.getByRole("dialog")).findByRole("alert"))
      .toHaveTextContent("Des équipements actifs sont rattachés à ce département.");
  });
});
