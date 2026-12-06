import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, vi } from "vitest";

import { clearSession } from "../api/client";
import type { SparePart, StockTransaction } from "../api/types";
import {
  COMPANY_ID,
  STOCK_ADMIN,
  STOCK_MANAGER,
  STOCK_VIEWER,
  invPath,
  json,
  movement,
  part,
  renderApp,
  server,
  sp,
  type Call,
} from "../test/harness";
import { parseMoney, parseQuantity, signed } from "./values";

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  clearSession();
});

const user = () => userEvent.setup();
const page = <T,>(items: T[], total = items.length, offset = 0) => json(200, { items, total, limit: 25, offset });

/** The parts list, answering the low-stock counter (`low_stock=true&limit=1`) separately. */
const listing = (items: SparePart[], lowTotal = 0) => ({ query }: Call) =>
  query.get("limit") === "1" ? page([], lowTotal) : page(items);

/** A part with its ledger; the part's stock follows the recorded movements. */
function detail(initial: SparePart, ledger: StockTransaction[] = [movement()]) {
  let current = initial;
  return {
    get current() { return current; },
    set: (next: Partial<SparePart>) => { current = { ...current, ...next }; },
    handlers: {
      [`GET ${sp("/p1")}`]: () => json(200, current),
      [`GET ${sp("/p1/transactions")}`]: ({ query }: Call) =>
        json(200, { items: ledger, total: ledger.length, limit: 20, offset: Number(query.get("offset") ?? 0) }),
    },
  };
}

describe("spare parts list", () => {
  test("lists parts with stock levels and low-stock indicators", async () => {
    server(STOCK_MANAGER, {
      [`GET ${sp()}`]: listing([
        part(),
        part({ id: "p2", part_number: "FLT-10", name: "Filtre à huile", quantity_on_hand: 2, is_low_stock: true }),
        part({ id: "p3", part_number: "BLT-A42", name: "Courroie A42", quantity_on_hand: 0, is_low_stock: true }),
      ], 2),
    });
    renderApp(invPath());

    const table = await screen.findByRole("table");
    const rows = within(table).getAllByRole("row");
    expect(within(rows[1]!).getByRole("link", { name: "BRG-6205" })).toBeInTheDocument();
    expect(within(rows[1]!).queryByText("Stock bas")).not.toBeInTheDocument();
    expect(within(rows[2]!).getByText("Stock bas")).toBeInTheDocument();
    expect(within(rows[3]!).getByText("Rupture")).toBeInTheDocument();
    expect(within(rows[1]!).getByText("12,50")).toBeInTheDocument();
    expect(await screen.findByText("2 pièces sont au niveau ou sous leur seuil minimum.")).toBeInTheDocument();
  });

  test("search is debounced and the low-stock filter goes to the API", async () => {
    const api = server(STOCK_MANAGER, { [`GET ${sp()}`]: listing([part()], 1) });
    renderApp(invPath());
    await screen.findByRole("table");

    await user().type(screen.getByLabelText("Rechercher"), "roulement");
    await waitFor(() => expect(api.find("GET", sp()).at(-1)?.query.get("search")).toBe("roulement"));
    expect(api.find("GET", sp()).filter((c) => c.query.get("search")).length).toBe(1);

    await user().click(await screen.findByRole("button", { name: "Afficher" }));
    await waitFor(() => expect(api.find("GET", sp()).at(-1)?.query.get("low_stock")).toBe("true"));
    expect(screen.getByLabelText("Sous le seuil uniquement")).toBeChecked();
    expect(screen.queryByRole("button", { name: "Afficher" })).not.toBeInTheDocument();
  });

  test("empty, no-match and error states", async () => {
    let fail = true;
    server(STOCK_MANAGER, {
      [`GET ${sp()}`]: ({ query }) => (fail ? json(500, { code: "internal_error" }) : page([], query.get("limit") === "1" ? 0 : 0)),
    });
    renderApp(invPath());
    expect(await screen.findByRole("alert")).toHaveTextContent("Une erreur est survenue");
    fail = false;
    await user().click(screen.getByRole("button", { name: "Réessayer" }));
    expect(await screen.findByText("Aucune pièce active")).toBeInTheDocument();
    await user().click(screen.getByLabelText("Inclure les archivées"));
    expect(await screen.findByText("Aucune pièce ne correspond")).toBeInTheDocument();
  });
});

describe("create and edit", () => {
  test("validates, then creates with an opening stock (no negative-stock flag for a non-administrator)", async () => {
    const api = server(STOCK_MANAGER, {
      [`POST ${sp()}`]: ({ body }) => json(201, part({ ...(body as Partial<SparePart>), id: "p9" })),
      [`GET ${sp("/p9")}`]: () => json(200, part({ id: "p9" })),
      [`GET ${sp("/p9/transactions")}`]: () => page([]),
    });
    const router = renderApp(invPath("/new"));
    const negative = await screen.findByLabelText("Autoriser le stock négatif");
    expect(negative).toBeDisabled();
    expect(screen.getByText("Seul un administrateur peut modifier ce réglage.")).toBeInTheDocument();

    await user().type(screen.getByLabelText(/^Référence/), "#bad");
    await user().clear(screen.getByLabelText(/^Coût unitaire/));
    await user().type(screen.getByLabelText(/^Coût unitaire/), "12,345");
    await user().click(screen.getByRole("button", { name: "Enregistrer la pièce" }));
    expect(screen.getByText(/commence par une lettre ou un chiffre/)).toBeInTheDocument();
    expect(screen.getByText(/Montant invalide/)).toBeInTheDocument();
    expect(screen.getAllByText("Champ obligatoire.").length).toBe(1); // the name
    expect(api.find("POST", sp())).toHaveLength(0);

    await user().clear(screen.getByLabelText(/^Référence/));
    await user().type(screen.getByLabelText(/^Référence/), "BRG-6206");
    await user().type(screen.getByLabelText(/^Désignation/), "Roulement 6206");
    await user().clear(screen.getByLabelText(/^Coût unitaire/));
    await user().type(screen.getByLabelText(/^Coût unitaire/), "8,5");
    await user().clear(screen.getByLabelText(/^Seuil minimum/));
    await user().type(screen.getByLabelText(/^Seuil minimum/), "3");
    await user().clear(screen.getByLabelText(/^Stock initial/));
    await user().type(screen.getByLabelText(/^Stock initial/), "12");
    await user().click(screen.getByRole("button", { name: "Enregistrer la pièce" }));

    await waitFor(() => expect(router.state.location.pathname).toBe(invPath("/p9")));
    expect(api.find("POST", sp())[0]?.body).toEqual({
      part_number: "BRG-6206", name: "Roulement 6206", description: null, minimum_stock: 3, unit_cost: "8.50",
      storage_location: null, opening_quantity: 12,
    });
  });

  test("an administrator can allow negative stock; a taken part number shows on its field", async () => {
    const api = server(STOCK_ADMIN, {
      [`POST ${sp()}`]: () => json(409, { code: "part_number_taken", detail: "taken" }),
    });
    renderApp(invPath("/new"));
    await user().type(await screen.findByLabelText(/^Référence/), "BRG-6205");
    await user().type(screen.getByLabelText(/^Désignation/), "Roulement");
    await user().click(screen.getByLabelText("Autoriser le stock négatif"));
    await user().click(screen.getByRole("button", { name: "Enregistrer la pièce" }));
    expect(await screen.findByText("Cette référence est déjà utilisée par une autre pièce.")).toBeInTheDocument();
    expect((api.find("POST", sp())[0]?.body as Record<string, unknown>).allow_negative_stock).toBe(true);
  });

  test("editing sends only the changed fields and never the stock", async () => {
    const d = detail(part());
    const api = server(STOCK_ADMIN, {
      ...d.handlers,
      [`PATCH ${sp("/p1")}`]: ({ body }) => {
        if ((body as Partial<SparePart>).allow_negative_stock === false) return json(409, { code: "negative_stock_present" });
        d.set(body as Partial<SparePart>);
        return json(200, d.current);
      },
    });
    const router = renderApp(invPath("/p1/edit"));
    const cost = await screen.findByLabelText(/^Coût unitaire/);
    expect(cost).toHaveValue("12,50");
    expect(screen.queryByLabelText(/Stock initial/)).not.toBeInTheDocument();
    expect(screen.getByText(/Le stock ne se modifie pas ici/)).toBeInTheDocument();
    await user().clear(cost);
    await user().type(cost, "13");
    await user().click(screen.getByRole("button", { name: "Enregistrer" }));
    await waitFor(() => expect(router.state.location.pathname).toBe(invPath("/p1")));
    expect(api.find("PATCH", sp("/p1"))[0]?.body).toEqual({ unit_cost: "13.00" });
    expect(await screen.findByText("Modifications enregistrées.")).toBeInTheDocument();
  });

  test("switching negative stock off while stock is negative is explained on the setting", async () => {
    const d = detail(part({ allow_negative_stock: true, quantity_on_hand: -2 }));
    server(STOCK_ADMIN, {
      ...d.handlers,
      [`PATCH ${sp("/p1")}`]: () => json(409, { code: "negative_stock_present" }),
    });
    renderApp(invPath("/p1/edit"));
    await user().click(await screen.findByLabelText("Autoriser le stock négatif"));
    await user().click(screen.getByRole("button", { name: "Enregistrer" }));
    expect(await screen.findByText(/Le stock est négatif : ramenez-le à zéro/)).toBeInTheDocument();
  });
});

describe("stock movements", () => {
  test("a receipt goes through the ledger API and shows the balance it returns", async () => {
    const d = detail(part());
    const api = server(STOCK_MANAGER, {
      ...d.handlers,
      [`POST ${sp("/p1/transactions")}`]: ({ body }) => {
        d.set({ quantity_on_hand: 17, unit_cost: "12.80" });
        return json(201, movement({ id: "t2", ...(body as object), quantity_change: 5, balance_after: 17 }));
      },
    });
    renderApp(invPath("/p1"));
    await user().click(await screen.findByRole("button", { name: /Mouvement de stock/ }));
    const dialog = await screen.findByRole("dialog");
    // The part already has movements: no opening balance.
    expect(within(dialog).queryByLabelText(/Stock initial/)).not.toBeInTheDocument();
    expect(within(dialog).getByLabelText(/Entrée/)).toBeChecked();

    await user().type(within(dialog).getByLabelText(/^Quantité/), "5");
    expect(within(dialog).getByText(/Solde après le mouvement : 15/)).toBeInTheDocument();
    await user().type(within(dialog).getByLabelText(/Coût unitaire d'achat/), "12,8");
    await user().click(within(dialog).getByLabelText(/nouveau coût unitaire/));
    await user().click(within(dialog).getByRole("button", { name: "Enregistrer le mouvement" }));

    expect(await screen.findByText("Entrée enregistré(e). Nouveau solde : 17.")).toBeInTheDocument();
    expect(api.find("POST", sp("/p1/transactions"))[0]?.body).toEqual({
      transaction_type: "receipt", quantity: 5, unit_cost: "12.80", update_unit_cost: true,
    });
    // The part is reloaded from the API, never patched locally.
    await waitFor(() => expect(screen.getAllByText("17").length).toBeGreaterThan(0));
  });

  test("an adjustment needs a reason and an explicit confirmation", async () => {
    const d = detail(part());
    const api = server(STOCK_MANAGER, {
      ...d.handlers,
      [`POST ${sp("/p1/transactions")}`]: () => {
        d.set({ quantity_on_hand: 7 });
        return json(201, movement({ id: "t3", transaction_type: "adjustment", quantity_change: -3, balance_after: 7 }));
      },
    });
    renderApp(invPath("/p1"));
    await user().click(await screen.findByRole("button", { name: /Mouvement de stock/ }));
    const dialog = await screen.findByRole("dialog");
    await user().click(within(dialog).getByLabelText(/Ajustement/));
    expect(within(dialog).getByLabelText("Sens de l'ajustement")).toHaveValue("remove");
    await user().type(within(dialog).getByLabelText(/^Quantité/), "3");
    await user().click(within(dialog).getByRole("button", { name: "Vérifier l'ajustement" }));
    expect(within(dialog).getByText("Champ obligatoire.")).toBeInTheDocument();

    await user().type(within(dialog).getByLabelText(/Motif de l'ajustement/), "Inventaire annuel : 3 pièces abîmées");
    await user().click(within(dialog).getByRole("button", { name: "Vérifier l'ajustement" }));
    const confirm = await screen.findByRole("dialog", { name: "Confirmer l'ajustement" });
    expect(confirm).toHaveTextContent("BRG-6205 : 10 → 7 (−3)");
    expect(api.find("POST", sp("/p1/transactions"))).toHaveLength(0);

    await user().click(within(confirm).getByRole("button", { name: "Confirmer l'ajustement" }));
    expect(await screen.findByText("Ajustement enregistré(e). Nouveau solde : 7.")).toBeInTheDocument();
    expect(api.find("POST", sp("/p1/transactions"))[0]?.body).toEqual({
      transaction_type: "adjustment", quantity: -3, note: "Inventaire annuel : 3 pièces abîmées",
    });
  });

  test("insufficient stock: caught before sending, and the API refusal is shown on the quantity", async () => {
    const d = detail(part());
    const api = server(STOCK_MANAGER, {
      ...d.handlers,
      [`POST ${sp("/p1/transactions")}`]: () => {
        d.set({ quantity_on_hand: 2 }); // another user took stock meanwhile
        return json(409, { code: "insufficient_stock", detail: "Only 2 left" });
      },
    });
    renderApp(invPath("/p1"));
    await user().click(await screen.findByRole("button", { name: /Mouvement de stock/ }));
    const dialog = await screen.findByRole("dialog");
    await user().click(within(dialog).getByLabelText(/Ajustement/));
    await user().type(within(dialog).getByLabelText(/^Quantité/), "11");
    await user().type(within(dialog).getByLabelText(/Motif/), "Perte");
    await user().click(within(dialog).getByRole("button", { name: "Vérifier l'ajustement" }));
    expect(within(dialog).getByText("Stock insuffisant : 10 disponible(s).")).toBeInTheDocument();
    expect(api.find("POST", sp("/p1/transactions"))).toHaveLength(0);

    // Stock moved meanwhile (another user): the API refuses even though 8 ≤ 10 here.
    await user().clear(within(dialog).getByLabelText(/^Quantité/));
    await user().type(within(dialog).getByLabelText(/^Quantité/), "8");
    await user().click(within(dialog).getByRole("button", { name: "Vérifier l'ajustement" }));
    await user().click(within(await screen.findByRole("dialog", { name: "Confirmer l'ajustement" }))
      .getByRole("button", { name: "Confirmer l'ajustement" }));
    const form = await screen.findByRole("dialog", { name: /Mouvement de stock/ });
    // The part is refetched: the message and the page show the real balance.
    expect(await within(form).findByText("Stock insuffisant : 2 disponible(s).")).toBeInTheDocument();
    expect(within(form).getByLabelText(/^Quantité/)).toHaveAttribute("aria-invalid", "true");
    expect(api.find("GET", sp("/p1")).length).toBeGreaterThan(1);
  });

  test("a part that allows negative stock can go below zero, with a warning", async () => {
    const api = server(STOCK_MANAGER, {
      ...detail(part({ allow_negative_stock: true, quantity_on_hand: 1 })).handlers,
      [`POST ${sp("/p1/transactions")}`]: () => json(201, movement({ transaction_type: "adjustment", quantity_change: -3,
        balance_after: -2 })),
    });
    renderApp(invPath("/p1"));
    expect(await screen.findByText("Négatif autorisé")).toBeInTheDocument();
    await user().click(screen.getByRole("button", { name: /Mouvement de stock/ }));
    const dialog = await screen.findByRole("dialog");
    await user().click(within(dialog).getByLabelText(/Ajustement/));
    await user().type(within(dialog).getByLabelText(/^Quantité/), "3");
    expect(within(dialog).getByText("Le solde deviendra négatif (autorisé pour cette pièce).")).toBeInTheDocument();
    await user().type(within(dialog).getByLabelText(/Motif/), "Sortie urgente");
    await user().click(within(dialog).getByRole("button", { name: "Vérifier l'ajustement" }));
    await user().click(within(await screen.findByRole("dialog", { name: "Confirmer l'ajustement" }))
      .getByRole("button", { name: "Confirmer l'ajustement" }));
    expect(await screen.findByText("Ajustement enregistré(e). Nouveau solde : -2.")).toBeInTheDocument();
    expect(api.find("POST", sp("/p1/transactions"))).toHaveLength(1);
  });

  test("a return can be linked to a work order found by reference, without showing its id", async () => {
    const WO = "99999999-9999-4999-8999-999999999999";
    const api = server(STOCK_MANAGER, {
      ...detail(part()).handlers,
      [`GET /companies/${COMPANY_ID}/work-orders`]: ({ query }) => page(query.get("search") === "WO-2026"
        ? [{ id: WO, reference: "WO-2026-000041", title: "Fuite séparateur", status: "completed" }] : []),
      [`POST ${sp("/p1/transactions")}`]: () => json(201, movement({ transaction_type: "return", quantity_change: 2,
        balance_after: 12, work_order_id: WO })),
    });
    renderApp(invPath("/p1"));
    await user().click(await screen.findByRole("button", { name: /Mouvement de stock/ }));
    const dialog = await screen.findByRole("dialog");
    await user().click(within(dialog).getByLabelText(/^Retour/));
    await user().type(within(dialog).getByLabelText(/^Quantité/), "2");
    await user().type(within(dialog).getByLabelText(/Rechercher un ordre de travail/), "WO-2026");
    const select = within(dialog).getByLabelText("Ordre de travail d'origine");
    await within(select).findByRole("option", { name: "WO-2026-000041 — Fuite séparateur" });
    await user().selectOptions(select, WO);
    expect(dialog).not.toHaveTextContent(WO);
    await user().click(within(dialog).getByRole("button", { name: "Enregistrer le mouvement" }));
    expect(await screen.findByText("Retour enregistré(e). Nouveau solde : 12.")).toBeInTheDocument();
    expect(api.find("POST", sp("/p1/transactions"))[0]?.body).toEqual({ transaction_type: "return", quantity: 2, work_order_id: WO });
  });

  test("an opening balance is offered only while the ledger is empty", async () => {
    const api = server(STOCK_MANAGER, {
      ...detail(part({ quantity_on_hand: 0, is_low_stock: true }), []).handlers,
      [`POST ${sp("/p1/transactions")}`]: () => json(201, movement({ transaction_type: "opening_balance", balance_after: 25 })),
    });
    renderApp(invPath("/p1"));
    expect(await screen.findByText("Aucun mouvement")).toBeInTheDocument();
    await user().click(screen.getByRole("button", { name: /Mouvement de stock/ }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByLabelText(/Stock initial/)).toBeChecked();
    await user().type(within(dialog).getByLabelText(/^Quantité/), "25");
    await user().click(within(dialog).getByRole("button", { name: "Enregistrer le mouvement" }));
    expect(await screen.findByText("Stock initial enregistré(e). Nouveau solde : 25.")).toBeInTheDocument();
    expect(api.find("POST", sp("/p1/transactions"))[0]?.body).toEqual({ transaction_type: "opening_balance", quantity: 25 });
  });
});

describe("part details and history", () => {
  test("the ledger shows each movement with its balance, its own unit cost and its origin", async () => {
    const WO = "99999999-9999-4999-8999-999999999999";
    server(STOCK_VIEWER, {
      ...detail(part({ quantity_on_hand: 3, is_low_stock: true }), [
        movement({ id: "t3", transaction_type: "consumption", quantity_change: -5, balance_after: 3, unit_cost: null,
          work_order_id: WO, intervention_part_id: "ip1", created_by: { membership_id: "m2", full_name: "Youssef Trabelsi" } }),
        movement({ id: "t2", transaction_type: "adjustment", quantity_change: -2, balance_after: 8, unit_cost: null,
          note: "Casse" }),
        movement({ id: "t1", transaction_type: "receipt", quantity_change: 10, balance_after: 10, unit_cost: "11.00",
          created_at: "2026-01-03T23:30:00Z" }),
      ]).handlers,
    });
    renderApp(invPath("/p1"));
    const ledger = await screen.findByRole("table", { name: "Historique des mouvements" });
    const rows = within(ledger).getAllByRole("row");
    expect(rows[1]).toHaveTextContent("Consommation");
    expect(rows[1]).toHaveTextContent("−5");
    expect(rows[1]).toHaveTextContent("Consommé lors d'une intervention");
    expect(rows[1]).toHaveTextContent("Youssef Trabelsi");
    expect(rows[2]).toHaveTextContent("Casse");
    expect(rows[3]).toHaveTextContent("+10");
    expect(rows[3]).toHaveTextContent("11,00"); // the cost recorded then, not today's 12,50
    // Shown in the company's time zone (Africa/Tunis, UTC+1), whatever the browser's zone.
    expect(rows[3]).toHaveTextContent("4 janv. 2026 00:30");
    expect(ledger).not.toHaveTextContent(WO);
    expect(screen.getByText(/Stock bas : 3 en stock pour un seuil de 4/)).toBeInTheDocument();
  });

  test("ledger pagination asks the API for the next page", async () => {
    const many = Array.from({ length: 20 }, (_, i) => movement({ id: `t${i}` }));
    const api = server(STOCK_VIEWER, {
      ...detail(part()).handlers,
      [`GET ${sp("/p1/transactions")}`]: ({ query }) => json(200, { items: many, total: 45, limit: 20,
        offset: Number(query.get("offset") ?? 0) }),
    });
    renderApp(invPath("/p1"));
    await screen.findByRole("table", { name: "Historique des mouvements" });
    await user().click(screen.getByRole("button", { name: "Suivant" }));
    await waitFor(() => expect(api.find("GET", sp("/p1/transactions")).at(-1)?.query.get("offset")).toBe("20"));
    expect(screen.getByText("Page 2 / 3")).toBeInTheDocument();
  });
});

describe("permissions and archived parts", () => {
  test("a read-only role sees stock but no create, edit, archive or movement action", async () => {
    server(STOCK_VIEWER, { [`GET ${sp()}`]: listing([part()]), ...detail(part()).handlers });
    const router = renderApp(invPath());
    await screen.findByRole("table");
    expect(screen.queryByRole("link", { name: /Nouvelle pièce/ })).not.toBeInTheDocument();
    await user().click(screen.getByRole("link", { name: "BRG-6205" }));
    await screen.findByRole("heading", { name: /Roulement 6205/ });
    expect(screen.queryByRole("button", { name: /Mouvement de stock/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Modifier" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Archiver" })).not.toBeInTheDocument();
    // Manage-only routes redirect.
    await router.navigate(invPath("/new"));
    await waitFor(() => expect(router.state.location.pathname).toBe(`/c/${COMPANY_ID}`));
  });

  test("the API stays the authority: a refused action is reported", async () => {
    server(STOCK_MANAGER, {
      ...detail(part()).handlers,
      [`POST ${sp("/p1/transactions")}`]: () => json(403, { code: "permission_denied", detail: "no" }),
    });
    renderApp(invPath("/p1"));
    await user().click(await screen.findByRole("button", { name: /Mouvement de stock/ }));
    const dialog = await screen.findByRole("dialog");
    await user().type(within(dialog).getByLabelText(/^Quantité/), "1");
    await user().click(within(dialog).getByRole("button", { name: "Enregistrer le mouvement" }));
    expect(await within(dialog).findByText("Votre rôle ne permet pas cette action.")).toBeInTheDocument();
  });

  test("archived parts accept no movement or edit, and can be restored", async () => {
    const d = detail(part({ archived_at: "2026-02-01T00:00:00Z" }));
    const api = server(STOCK_MANAGER, {
      ...d.handlers,
      [`POST ${sp("/p1/restore")}`]: () => { d.set({ archived_at: null }); return json(200, d.current); },
    });
    const router = renderApp(invPath("/p1"));
    expect(await screen.findByText(/aucun mouvement n'est possible/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Mouvement de stock/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Modifier" })).not.toBeInTheDocument();
    await user().click(screen.getByRole("button", { name: "Restaurer" }));
    expect(await screen.findByRole("button", { name: /Mouvement de stock/ })).toBeInTheDocument();
    expect(api.find("POST", sp("/p1/restore"))).toHaveLength(1);

    d.set({ archived_at: "2026-02-01T00:00:00Z" });
    await router.navigate(invPath("/p1/edit"));
    expect(await screen.findByText("Cette pièce est archivée : restaurez-la pour la modifier.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Enregistrer" })).not.toBeInTheDocument();
  });

  test("archiving asks for confirmation and reports the API's refusal", async () => {
    const api = server(STOCK_MANAGER, {
      ...detail(part()).handlers,
      [`POST ${sp("/p1/archive")}`]: () => json(409, { code: "spare_part_archived" }),
    });
    renderApp(invPath("/p1"));
    await user().click(await screen.findByRole("button", { name: "Archiver" }));
    const dialog = await screen.findByRole("dialog", { name: "Archiver BRG-6205 ?" });
    await user().click(within(dialog).getByRole("button", { name: "Archiver" }));
    expect(await within(dialog).findByText("Cette pièce est archivée : restaurez-la d'abord.")).toBeInTheDocument();
    expect(api.find("POST", sp("/p1/archive"))).toHaveLength(1);
  });

  test("company isolation: requests use the company in the URL, and another company's part is not found", async () => {
    const api = server(STOCK_MANAGER, {
      [`GET ${sp("/other")}`]: () => json(404, { code: "spare_part_not_found" }),
      [`GET ${sp("/other/transactions")}`]: () => json(404, { code: "spare_part_not_found" }),
    });
    renderApp(invPath("/other"));
    expect(await screen.findByText("Pièce introuvable dans cette entreprise.")).toBeInTheDocument();
    const companyCalls = api.calls.filter((c) => c.path.startsWith("/companies/"));
    expect(companyCalls.every((c) => c.path.startsWith(`/companies/${COMPANY_ID}/`))).toBe(true);
  });

  test("an expired session returns to the sign-in page", async () => {
    let revoked = false;
    server(STOCK_MANAGER, {
      [`GET ${sp()}`]: (call) => (revoked ? json(401, { code: "invalid_session" }) : listing([part()])(call)),
      "POST /auth/refresh": () => (revoked ? json(401, { code: "invalid_session" })
        : json(200, { access_token: "at", expires_at: new Date(Date.now() + 9e5).toISOString(), csrf_token: "cs" })),
    });
    const router = renderApp(invPath());
    await screen.findByRole("table");
    revoked = true;
    await user().click(screen.getByLabelText("Sous le seuil uniquement"));
    await waitFor(() => expect(router.state.location.pathname).toBe("/login"));
  });
});

describe("valuation", () => {
  test("company totals and each part's share", async () => {
    server(STOCK_MANAGER, {
      [`GET ${sp()}`]: listing([part(), part({ id: "p2", part_number: "FLT-10", stock_value: "375.00" })]),
      [`GET /companies/${COMPANY_ID}/dashboard`]: () => json(200, {
        inventory: { active_parts: 2, low_stock: 1, stock_value: "500.00" },
      }),
    });
    renderApp(invPath("/valuation"));
    expect(await screen.findByText("500,00")).toBeInTheDocument();
    expect(screen.getByText("Pièces actives").nextSibling).toHaveTextContent("2");
    expect(await screen.findByText("25 %")).toBeInTheDocument();
    expect(screen.getByText("75 %")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Exporter/ })).toBeInTheDocument();
  });

  test("without dashboard access the totals are explained, not requested", async () => {
    const api = server(STOCK_VIEWER, { [`GET ${sp()}`]: listing([part()]) });
    renderApp(invPath("/valuation"));
    expect(await screen.findByText(/Les totaux de l'entreprise nécessitent/)).toBeInTheDocument();
    expect(await screen.findByText("125,00")).toBeInTheDocument();
    expect(api.find("GET", `/companies/${COMPANY_ID}/dashboard`)).toHaveLength(0);
    expect(screen.queryByRole("button", { name: /Exporter/ })).not.toBeInTheDocument();
  });
});

describe("input helpers", () => {
  test("money, quantities and signs", () => {
    expect(parseMoney("12,5")).toBe("12.50");
    expect(parseMoney("1 200,00")).toBe("1200.00");
    expect(parseMoney("12,345")).toBeNull();
    expect(parseMoney("-3")).toBeNull();
    expect(parseQuantity("0")).toBe(0);
    expect(parseQuantity("0", 1)).toBeNull();
    expect(parseQuantity("1000001")).toBeNull();
    expect(parseQuantity("2.5")).toBeNull();
    expect(signed(4)).toBe("+4");
    expect(signed(-4)).toBe("−4");
  });
});
