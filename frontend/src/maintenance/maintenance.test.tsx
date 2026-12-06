import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, vi } from "vitest";

import { clearSession } from "../api/client";
import type {
  Intervention,
  MaintenancePlan,
  MaintenanceRequestDetail,
  Member,
  Role,
  WorkOrderDetail,
} from "../api/types";
import { COMPANY_ID, equipment, json, part, renderApp, server, type Call } from "../test/harness";
import { requestRights, workOrderRights } from "./rules";
import { dueDay, endOfDayIso, isEndOfDay, isoToZoned, zonedToIso } from "./time";

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  clearSession();
});

const user = () => userEvent.setup();
const page = <T,>(items: T[], total = items.length) => json(200, { items, total, limit: 25, offset: 0 });
const api = (suffix: string) => `/companies/${COMPANY_ID}${suffix}`;
const app = (suffix: string) => `/c/${COMPANY_ID}${suffix}`;

const REQUESTER = ["maintenance_request.view", "maintenance_request.create", "equipment.view"];
const REVIEWER = [...REQUESTER, "maintenance_request.review", "work_order.view", "work_order.create",
  "work_order.assign", "user.view"];
const MANAGER = [...REVIEWER, "work_order.manage", "work_order.execute", "intervention.record",
  "maintenance_plan.view", "maintenance_plan.manage", "spare_part.view"];
const TECHNICIAN = ["work_order.view", "work_order.execute", "intervention.record", "maintenance_plan.view",
  "spare_part.view"];
const VIEWER = ["maintenance_request.view", "work_order.view", "maintenance_plan.view", "equipment.view"];

const me = { membership_id: "m1", full_name: "Amira Ben Salah" };
const other = { membership_id: "m2", full_name: "Karim Trabelsi" };
const eqRef = { id: "e1", asset_code: "CMP-01", name: "Compresseur atelier", archived: false };

function request(overrides: Partial<MaintenanceRequestDetail> = {}): MaintenanceRequestDetail {
  return {
    id: "r1", reference: "MR-2026-000001", equipment: eqRef, title: "Fuite d'huile", description: "Traces sous le carter.",
    priority: "high", status: "submitted", requested_by: other, reviewed_by: null, reviewed_at: null,
    rejection_reason: null, work_order_ids: [], attachment_count: 0, created_at: "2026-12-01T08:00:00Z",
    updated_at: "2026-12-01T08:00:00Z",
    status_history: [{ from_status: null, to_status: "submitted", changed_by: other, note: null, changed_at: "2026-12-01T08:00:00Z" }],
    ...overrides,
  };
}

function workOrder(overrides: Partial<WorkOrderDetail> = {}): WorkOrderDetail {
  return {
    id: "w1", reference: "WO-2026-000001", equipment: eqRef, request_id: null, plan_id: null, plan_due_date: null,
    title: "Remplacer le joint", description: null, work_type: "corrective", priority: "medium", status: "assigned",
    due_at: "2026-12-10T22:59:00Z", is_overdue: false, started_at: null, completed_at: null, cancelled_at: null,
    completion_summary: null, created_by: other,
    assignees: [{ membership_id: "m1", full_name: me.full_name, assigned_by: other, assigned_at: "2026-12-01T09:00:00Z" }],
    task_count: 1, tasks_completed: 0, created_at: "2026-12-01T09:00:00Z", updated_at: "2026-12-01T09:00:00Z",
    tasks: [{ id: "t1", sequence_number: 1, description: "Contrôler le joint", is_completed: false, completed_at: null,
      completed_by: null, notes: null, from_plan: false }],
    status_history: [{ from_status: null, to_status: "assigned", changed_by: other, note: null, changed_at: "2026-12-01T09:00:00Z" }],
    ...overrides,
  };
}

function plan(overrides: Partial<MaintenancePlan> = {}): MaintenancePlan {
  return {
    id: "pl1", equipment: eqRef, name: "Vidange mensuelle", description: null, frequency: "monthly", interval_value: 1,
    start_date: "2026-11-20", next_due_date: "2026-12-20", assigned_to: me, is_active: true,
    tasks: [{ id: "pt1", sequence_number: 1, description: "Vidanger l'huile" }], work_order_count: 0,
    created_at: "2026-11-01T08:00:00Z", updated_at: "2026-11-01T08:00:00Z", ...overrides,
  };
}

function intervention(overrides: Partial<Intervention> = {}): Intervention {
  return {
    id: "i1", work_order_id: "w1", performed_by: me, work_performed: "Joint remplacé", failure_symptoms: null,
    root_cause: null, started_at: "2026-12-02T08:00:00Z", completed_at: null, labor_minutes: 45, labor_cost: "30.50",
    other_cost: "0.00", parts_cost: "0.00", created_at: "2026-12-02T09:00:00Z", updated_at: "2026-12-02T09:00:00Z",
    ...overrides,
  };
}

const member = (id: string, name: string, roleId: string): Member => ({
  membership_id: id, user_id: `u-${id}`, email: `${id}@example.com`, full_name: name, status: "active",
  joined_at: "2026-01-01T00:00:00Z", disabled_at: null,
  role: { id: roleId, name: roleId === "tech" ? "Technicien" : "Lecteur", is_system: true, template_key: null },
});
const roles: Role[] = [
  { id: "tech", name: "Technicien", is_system: true, template_key: null, description: null,
    permissions: ["work_order.view", "work_order.execute"], member_count: 2 },
  { id: "view", name: "Lecteur", is_system: true, template_key: null, description: null,
    permissions: ["work_order.view"], member_count: 1 },
];
const peopleHandlers = {
  [`GET ${api("/members")}`]: () => page([member("m1", me.full_name, "tech"), member("m2", other.full_name, "tech"),
    member("m3", "Sami Lecteur", "view")]),
  [`GET ${api("/roles")}`]: () => json(200, roles),
};

/** A work order whose state follows the status transitions posted to it. */
function workOrderApi(initial: WorkOrderDetail, extra: Record<string, (call: Call) => Response> = {}) {
  let current = initial;
  return {
    get current() { return current; },
    handlers: {
      [`GET ${api("/work-orders/w1")}`]: () => json(200, current),
      [`GET ${api("/work-orders/w1/comments")}`]: () => json(200, []),
      [`GET ${api("/work-orders/w1/interventions")}`]: () => json(200, []),
      [`POST ${api("/work-orders/w1/status")}`]: ({ body }: Call) => {
        const { status } = body as { status: WorkOrderDetail["status"] };
        current = { ...current, status };
        return json(200, current);
      },
      ...peopleHandlers,
      ...extra,
    },
  };
}

// ------------------------------------------------------------------------ pure helpers

describe("company time zone helpers", () => {
  test("convert wall-clock times of the company to UTC and back", () => {
    expect(zonedToIso("2026-12-06T10:30", "Africa/Tunis")).toBe("2026-12-06T09:30:00.000Z");
    expect(isoToZoned("2026-12-06T09:30:00Z", "Africa/Tunis")).toBe("2026-12-06T10:30");
    // Daylight saving: Paris is UTC+2 in July and UTC+1 in January.
    expect(zonedToIso("2026-07-01T08:00", "Europe/Paris")).toBe("2026-07-01T06:00:00.000Z");
    expect(zonedToIso("2026-01-01T08:00", "Europe/Paris")).toBe("2026-01-01T07:00:00.000Z");
    expect(zonedToIso("not a time", "Africa/Tunis")).toBeNull();
  });

  test("due dates are the end of the company's day", () => {
    expect(endOfDayIso("2026-12-10", "Africa/Tunis")).toBe("2026-12-10T22:59:00.000Z");
    expect(endOfDayIso("", "Africa/Tunis")).toBeNull();
    expect(dueDay("2026-12-10T22:59:00Z", "Africa/Tunis")).toBe("2026-12-10");
    // A deadline at 00:00 (generated preventive work orders) is the end of the previous day.
    expect(dueDay("2026-12-20T23:00:00Z", "Africa/Tunis")).toBe("2026-12-20");
    expect(isEndOfDay("2026-12-20T23:00:00Z", "Africa/Tunis")).toBe(true);
    expect(isEndOfDay("2026-12-20T13:15:00Z", "Africa/Tunis")).toBe(false);
  });
});

describe("action rules (display hints mirroring the API)", () => {
  const ctx = (permissions: string[], membership_id = "m1") => ({ can: (p: string) => permissions.includes(p), membership_id });

  test("requests: requester edits only while submitted; reviewers review and convert", () => {
    const mine = request({ requested_by: me });
    expect(requestRights(mine, ctx(REQUESTER))).toMatchObject({ edit: true, startReview: false, approve: false,
      reject: false, convert: false, attach: true });
    expect(requestRights({ ...mine, status: "under_review" }, ctx(REQUESTER)).edit).toBe(false);
    expect(requestRights(request(), ctx(REQUESTER))).toMatchObject({ edit: false, attach: false });
    expect(requestRights(request({ status: "under_review" }), ctx(REVIEWER))).toMatchObject({ edit: true,
      startReview: false, approve: true, reject: true, convert: true });
    const converted = requestRights(request({ status: "converted" }), ctx(REVIEWER));
    expect(converted).toMatchObject({ open: false, edit: false, reject: false, convert: false, extraWorkOrder: true });
  });

  test("work orders: executors work only on their own orders and never cancel", () => {
    const assigned = workOrder();
    expect(workOrderRights(assigned, ctx(TECHNICIAN)).transitions).toEqual(["in_progress", "on_hold"]);
    expect(workOrderRights(assigned, ctx(TECHNICIAN, "m9")).transitions).toEqual([]);
    expect(workOrderRights(assigned, ctx(MANAGER, "m9")).transitions).toEqual(["in_progress", "on_hold", "cancelled"]);
    const running = workOrder({ status: "in_progress" });
    expect(workOrderRights(running, ctx(TECHNICIAN))).toMatchObject({ tickTasks: true, record: true, edit: false,
      assign: false, manageTasks: false });
    expect(workOrderRights(assigned, ctx(TECHNICIAN))).toMatchObject({ tickTasks: false, record: false });
    expect(workOrderRights(workOrder({ status: "completed" }), ctx(MANAGER))).toMatchObject({ open: false,
      transitions: [], edit: false, assign: false });
    expect(workOrderRights(running, ctx(VIEWER))).toMatchObject({ worker: false, comment: false, transitions: [] });
  });
});

// ------------------------------------------------------------------------ requests

describe("maintenance requests", () => {
  test("list shows requests; a read-only role gets no create button", async () => {
    server(VIEWER, { [`GET ${api("/maintenance-requests")}`]: () => page([request()]) });
    renderApp(app("/requests"));
    expect((await screen.findAllByText("MR-2026-000001")).length).toBeGreaterThan(0);
    expect(screen.getAllByText("Fuite d'huile").length).toBeGreaterThan(0);
    expect(screen.queryByRole("link", { name: /Nouvelle demande/ })).not.toBeInTheDocument();
  });

  test("filters are sent to the API", async () => {
    const backend = server(REQUESTER, { [`GET ${api("/maintenance-requests")}`]: () => page([request()]) });
    renderApp(app("/requests"));
    await screen.findAllByText("MR-2026-000001");
    await user().click(screen.getByLabelText("Mes demandes uniquement"));
    await waitFor(() => expect(backend.find("GET", api("/maintenance-requests")).at(-1)?.query.get("mine")).toBe("true"));
  });

  test("routes are guarded by the view permission", async () => {
    server(["equipment.view"], { [`GET ${api("/equipment")}`]: () => page([]) });
    const router = renderApp(app("/requests"));
    await waitFor(() => expect(router.state.location.pathname).toBe(app("")));
  });

  test("creating a request posts it and opens it", async () => {
    const backend = server(REQUESTER, {
      [`GET ${api("/equipment")}`]: () => page([{ id: "e1", asset_code: "CMP-01", name: "Compresseur atelier" }]),
      [`POST ${api("/maintenance-requests")}`]: () => json(201, request({ requested_by: me })),
      [`GET ${api("/maintenance-requests/r1")}`]: () => json(200, request({ requested_by: me })),
      [`GET ${api("/maintenance-requests/r1/attachments")}`]: () => json(200, []),
    });
    const router = renderApp(app("/requests/new?equipment_id=e1"));
    const submit = await screen.findByRole("button", { name: "Soumettre la demande" });
    await user().click(submit);
    expect(await screen.findAllByText("Champ obligatoire.")).not.toHaveLength(0);
    expect(backend.find("POST", api("/maintenance-requests"))).toHaveLength(0);

    await user().type(screen.getByPlaceholderText("Ex. : fuite d'huile au niveau du carter"), "Fuite d'huile");
    await user().type(screen.getByLabelText(/Description du problème/), "Traces sous le carter.");
    await user().click(submit);
    await waitFor(() => expect(router.state.location.pathname).toBe(app("/requests/r1")));
    expect(backend.find("POST", api("/maintenance-requests"))[0]?.body).toEqual({
      equipment_id: "e1", title: "Fuite d'huile", description: "Traces sous le carter.", priority: "medium",
    });
  });

  test("an equipment given in the link is shown even when outside the search results", async () => {
    const backend = server(REQUESTER, {
      [`GET ${api("/equipment")}`]: () => page([equipment()]),
      [`GET ${api("/equipment/e9")}`]: () => json(200, equipment({ id: "e9", asset_code: "PMP-09", name: "Pompe doseuse" })),
      [`POST ${api("/maintenance-requests")}`]: () => json(201, request({ requested_by: me })),
      [`GET ${api("/maintenance-requests/r1")}`]: () => json(200, request({ requested_by: me })),
      [`GET ${api("/maintenance-requests/r1/attachments")}`]: () => json(200, []),
    });
    renderApp(app("/requests/new?equipment_id=e9"));
    const select = await screen.findByRole("combobox", { name: "Équipement" });
    await waitFor(() => expect(within(select).getByRole("option", { name: /PMP-09/ })).toBeInTheDocument());
    expect(select).toHaveValue("e9");
    await user().type(screen.getByPlaceholderText("Ex. : fuite d'huile au niveau du carter"), "Fuite");
    await user().type(screen.getByLabelText(/Description du problème/), "Goutte à goutte.");
    await user().click(screen.getByRole("button", { name: "Soumettre la demande" }));
    await waitFor(() => expect(backend.find("POST", api("/maintenance-requests"))[0]?.body)
      .toMatchObject({ equipment_id: "e9" }));
  });

  test("an unknown or archived equipment in the link is cleared, not sent", async () => {
    const backend = server(REQUESTER, {
      [`GET ${api("/equipment")}`]: () => page([equipment()]),
      [`GET ${api("/equipment/gone")}`]: () => json(404, { code: "equipment_not_found", detail: "x" }),
    });
    renderApp(app("/requests/new?equipment_id=gone"));
    const select = await screen.findByRole("combobox", { name: "Équipement" });
    await waitFor(() => expect(backend.find("GET", api("/equipment/gone"))).toHaveLength(1));
    await waitFor(() => expect(select).toHaveValue(""));
    await user().type(screen.getByPlaceholderText("Ex. : fuite d'huile au niveau du carter"), "Fuite");
    await user().type(screen.getByLabelText(/Description du problème/), "Goutte à goutte.");
    await user().click(screen.getByRole("button", { name: "Soumettre la demande" }));
    expect(await screen.findByText("Champ obligatoire.")).toBeInTheDocument();
    expect(backend.find("POST", api("/maintenance-requests"))).toHaveLength(0);
  });

  test("a failed equipment search is explained", async () => {
    server(REQUESTER, {
      [`GET ${api("/equipment")}`]: () => json(403, { code: "permission_denied", detail: "x" }),
    });
    renderApp(app("/requests/new"));
    expect(await screen.findByText("Votre rôle ne permet pas cette action.")).toBeInTheDocument();
  });

  test("the requester uploads and deletes an attachment", async () => {
    const attachment = { id: "a1", request_id: "r1", attachment_type: "photo" as const, file_name: "fuite.png",
      content_type: "image/png", size_bytes: 3, uploaded_by: me, created_at: "2026-12-01T09:00:00Z" };
    let attachments: (typeof attachment)[] = [];
    const backend = server(REQUESTER, {
      [`GET ${api("/maintenance-requests/r1")}`]: () => json(200, request({ requested_by: me })),
      [`GET ${api("/maintenance-requests/r1/attachments")}`]: () => json(200, attachments),
      [`POST ${api("/maintenance-requests/r1/attachments")}`]: () => { attachments = [attachment]; return json(201, attachment); },
      [`DELETE ${api("/maintenance-requests/r1/attachments/a1")}`]: () => { attachments = []; return json(204, undefined); },
    });
    renderApp(app("/requests/r1"));
    const input = await screen.findByLabelText("Ajouter une photo ou un document");
    await user().upload(input, new File(["png"], "fuite.png", { type: "image/png" }));
    expect(await screen.findByText("fuite.png")).toBeInTheDocument();
    const sent = backend.find("POST", api("/maintenance-requests/r1/attachments"))[0]?.body;
    expect(sent).toBeInstanceOf(FormData);
    expect(((sent as FormData).get("file") as File).name).toBe("fuite.png");

    await user().click(screen.getByRole("button", { name: "Supprimer fuite.png" }));
    const dialog = await screen.findByRole("dialog");
    await user().click(within(dialog).getByRole("button", { name: "Supprimer" }));
    await waitFor(() => expect(backend.find("DELETE", api("/maintenance-requests/r1/attachments/a1"))).toHaveLength(1));
    expect(await screen.findByText("Aucune pièce jointe.")).toBeInTheDocument();
  });

  test("an unsupported attachment is refused before uploading", async () => {
    const backend = server(REQUESTER, {
      [`GET ${api("/maintenance-requests/r1")}`]: () => json(200, request({ requested_by: me })),
      [`GET ${api("/maintenance-requests/r1/attachments")}`]: () => json(200, []),
    });
    renderApp(app("/requests/r1"));
    const input = await screen.findByLabelText("Ajouter une photo ou un document");
    await userEvent.setup({ applyAccept: false }).upload(input, new File(["x"], "script.exe"));
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(backend.find("POST", api("/maintenance-requests/r1/attachments"))).toHaveLength(0);
  });

  test("the search box follows the URL on navigation", async () => {
    server(REQUESTER, { [`GET ${api("/maintenance-requests")}`]: () => page([request()]) });
    const router = renderApp(app("/requests?search=fuite"));
    const box = await screen.findByLabelText("Rechercher");
    expect(box).toHaveValue("fuite");
    await router.navigate(app("/requests?search=pompe"));
    await waitFor(() => expect(box).toHaveValue("pompe"));
    await router.navigate(app("/requests"));
    await waitFor(() => expect(box).toHaveValue(""));
  });

  test("a requester sees no review actions on someone else's request", async () => {
    server(REQUESTER, {
      [`GET ${api("/maintenance-requests/r1")}`]: () => json(200, request()),
      [`GET ${api("/maintenance-requests/r1/attachments")}`]: () => json(200, []),
    });
    renderApp(app("/requests/r1"));
    expect(await screen.findByText(/MR-2026-000001/)).toBeInTheDocument();
    for (const name of ["Prendre en charge", "Approuver", "Rejeter", "Créer l'ordre de travail", "Modifier"]) {
      expect(screen.queryByRole("button", { name })).not.toBeInTheDocument();
      expect(screen.queryByRole("link", { name })).not.toBeInTheDocument();
    }
  });

  test("rejecting requires a reason", async () => {
    const backend = server(REVIEWER, {
      [`GET ${api("/maintenance-requests/r1")}`]: () => json(200, request()),
      [`GET ${api("/maintenance-requests/r1/attachments")}`]: () => json(200, []),
      [`POST ${api("/maintenance-requests/r1/reject")}`]: () =>
        json(200, request({ status: "rejected", rejection_reason: "Doublon" })),
    });
    renderApp(app("/requests/r1"));
    await user().click(await screen.findByRole("button", { name: "Rejeter" }));
    const dialog = await screen.findByRole("dialog");
    await user().click(within(dialog).getByRole("button", { name: "Rejeter" }));
    expect(await within(dialog).findByText("Champ obligatoire.")).toBeInTheDocument();
    expect(backend.find("POST", api("/maintenance-requests/r1/reject"))).toHaveLength(0);
    await user().type(within(dialog).getByLabelText(/Motif du rejet/), "Doublon");
    await user().click(within(dialog).getByRole("button", { name: "Rejeter" }));
    await waitFor(() => expect(backend.find("POST", api("/maintenance-requests/r1/reject"))[0]?.body)
      .toEqual({ reason: "Doublon" }));
  });

  test("converting creates the work order with an end-of-day due date and opens it", async () => {
    const backend = server(REVIEWER, {
      ...peopleHandlers,
      [`GET ${api("/maintenance-requests/r1")}`]: () => json(200, request({ status: "under_review" })),
      [`GET ${api("/maintenance-requests/r1/attachments")}`]: () => json(200, []),
      [`POST ${api("/maintenance-requests/r1/convert")}`]: () => json(201, workOrder({ request_id: "r1" })),
    });
    const router = renderApp(app("/requests/r1"));
    await user().click(await screen.findByRole("button", { name: "Créer l'ordre de travail" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByLabelText(/Titre/)).toHaveValue("Fuite d'huile");
    // Only members whose role can execute work orders are offered.
    expect(await within(dialog).findByLabelText(/Karim Trabelsi/)).toBeInTheDocument();
    expect(within(dialog).queryByText(/Sami Lecteur/)).not.toBeInTheDocument();
    await user().click(within(dialog).getByLabelText(/Karim Trabelsi/));
    await user().type(within(dialog).getByLabelText(/Échéance/), "2026-12-10");
    await user().type(within(dialog).getByPlaceholderText(/Nouvelle étape/), "Contrôler le joint{Enter}");
    await user().click(within(dialog).getByRole("button", { name: "Créer l'ordre de travail" }));
    await waitFor(() => expect(router.state.location.pathname).toBe(app("/work-orders/w1")));
    expect(backend.find("POST", api("/maintenance-requests/r1/convert"))[0]?.body).toMatchObject({
      title: "Fuite d'huile", priority: "high", due_at: "2026-12-10T22:59:00.000Z",
      assignee_membership_ids: ["m2"], tasks: ["Contrôler le joint"],
    });
  });
});

// ------------------------------------------------------------------------ work orders

describe("work orders", () => {
  test("an assigned technician can start but not edit, cancel or assign", async () => {
    const wo = workOrderApi(workOrder());
    const backend = server(TECHNICIAN, wo.handlers);
    renderApp(app("/work-orders/w1"));
    await user().click(await screen.findByRole("button", { name: "Démarrer" }));
    await waitFor(() => expect(backend.find("POST", api("/work-orders/w1/status"))[0]?.body)
      .toMatchObject({ status: "in_progress" }));
    expect(await screen.findByRole("button", { name: "Terminer" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Annuler l'OT" })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Modifier" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Assigner" })).not.toBeInTheDocument();
  });

  test("a technician not assigned to the order gets no actions", async () => {
    server(TECHNICIAN, workOrderApi(workOrder({ assignees: [] })).handlers);
    renderApp(app("/work-orders/w1"));
    expect(await screen.findByText(/WO-2026-000001/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Démarrer" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Enregistrer une intervention/ })).not.toBeInTheDocument();
  });

  test("completing requires a summary", async () => {
    const wo = workOrderApi(workOrder({ status: "in_progress" }));
    const backend = server(MANAGER, wo.handlers);
    renderApp(app("/work-orders/w1"));
    await user().click(await screen.findByRole("button", { name: "Terminer" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText(/1 étape de la liste de contrôle n'est pas cochée/)).toBeInTheDocument();
    await user().click(within(dialog).getByRole("button", { name: "Terminer" }));
    expect(await within(dialog).findByText("Champ obligatoire.")).toBeInTheDocument();
    expect(backend.find("POST", api("/work-orders/w1/status"))).toHaveLength(0);
    await user().type(within(dialog).getByLabelText(/Compte rendu/), "Joint remplacé.");
    await user().click(within(dialog).getByRole("button", { name: "Terminer" }));
    await waitFor(() => expect(backend.find("POST", api("/work-orders/w1/status"))[0]?.body)
      .toMatchObject({ status: "completed", completion_summary: "Joint remplacé." }));
  });

  test("recording an intervention posts it in the company's time zone", async () => {
    const backend = server(MANAGER, workOrderApi(workOrder({ status: "in_progress" }), {
      [`POST ${api("/work-orders/w1/interventions")}`]: () => json(201, intervention()),
    }).handlers);
    renderApp(app("/work-orders/w1"));
    await user().click(await screen.findByRole("button", { name: /Enregistrer une intervention/ }));
    const dialog = await screen.findByRole("dialog");
    await user().click(within(dialog).getByRole("button", { name: "Enregistrer" }));
    expect(await within(dialog).findByText("Champ obligatoire.")).toBeInTheDocument();
    await user().type(within(dialog).getByLabelText(/Travaux réalisés/), "Joint remplacé");
    fireEvent.change(within(dialog).getByLabelText(/^Début/), { target: { value: "2026-12-02T09:00" } });
    await user().type(within(dialog).getByLabelText(/Temps passé/), "30");
    const labor = within(dialog).getByLabelText(/Main-d'œuvre/);
    await user().clear(labor);
    await user().type(labor, "12,5");
    await user().click(within(dialog).getByRole("button", { name: "Enregistrer" }));
    await waitFor(() => expect(backend.find("POST", api("/work-orders/w1/interventions"))[0]?.body).toEqual({
      work_performed: "Joint remplacé", failure_symptoms: null, root_cause: null,
      started_at: "2026-12-02T08:00:00.000Z", completed_at: null, labor_minutes: 30,
      labor_cost: "12.50", other_cost: "0.00",
    }));
  });

  test("posting a comment", async () => {
    const backend = server(TECHNICIAN, workOrderApi(workOrder(), {
      [`POST ${api("/work-orders/w1/comments")}`]: () =>
        json(201, { id: "c1", author: me, body: "Pièce commandée", created_at: "", updated_at: "" }),
    }).handlers);
    renderApp(app("/work-orders/w1"));
    await user().type(await screen.findByLabelText("Ajouter un commentaire"), "  Pièce commandée ");
    await user().click(screen.getByRole("button", { name: "Publier" }));
    await waitFor(() => expect(backend.find("POST", api("/work-orders/w1/comments"))[0]?.body)
      .toEqual({ body: "Pièce commandée" }));
  });

  test("no assign button once every technician is assigned", async () => {
    server(MANAGER, workOrderApi(workOrder({ assignees: [
      { membership_id: "m1", full_name: me.full_name, assigned_by: null, assigned_at: "2026-12-01T09:00:00Z" },
      { membership_id: "m2", full_name: other.full_name, assigned_by: null, assigned_at: "2026-12-01T09:00:00Z" },
    ] })).handlers);
    renderApp(app("/work-orders/w1"));
    expect(await screen.findByText("Tous les techniciens disponibles sont déjà assignés.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Assigner" })).not.toBeInTheDocument();
  });

  test("assignable members are read past the first page", async () => {
    const first = Array.from({ length: 200 }, (_, i) => member(`x${i}`, `Membre ${String(i).padStart(3, "0")}`, "view"));
    server(MANAGER, workOrderApi(workOrder(), {
      [`GET ${api("/members")}`]: ({ query }) => json(200, {
        items: query.get("offset") === "200" ? [member("m9", "Zoé Dernière", "tech")] : first,
        total: 201, limit: 200, offset: Number(query.get("offset")),
      }),
    }).handlers);
    renderApp(app("/work-orders/w1"));
    const picker = await screen.findByRole("combobox", { name: "Ajouter un technicien" });
    await waitFor(() => expect(within(picker).getByRole("option", { name: /Zoé Dernière/ })).toBeInTheDocument());
  });

  test("creating from a request without access to requests still works", async () => {
    const backend = server(["work_order.view", "work_order.create"], {
      [`POST ${api("/work-orders")}`]: () => json(201, workOrder({ request_id: "r1" })),
      ...workOrderApi(workOrder({ request_id: "r1" })).handlers,
    });
    const router = renderApp(app("/work-orders/new?request_id=r1"));
    expect(await screen.findByText(/lié à la demande d'intervention/)).toBeInTheDocument();
    expect(backend.find("GET", api("/maintenance-requests/r1"))).toHaveLength(0);
    await user().type(screen.getByLabelText(/Titre/), "Remplacer le joint");
    await user().click(screen.getByRole("button", { name: "Créer l'ordre de travail" }));
    await waitFor(() => expect(router.state.location.pathname).toBe(app("/work-orders/w1")));
    expect(backend.find("POST", api("/work-orders"))[0]?.body).toMatchObject({ request_id: "r1", title: "Remplacer le joint" });
    expect(backend.find("POST", api("/work-orders"))[0]?.body).not.toHaveProperty("equipment_id");
  });

  test("the add-assignee picker leaves out members already assigned", async () => {
    server(MANAGER, workOrderApi(workOrder()).handlers);
    renderApp(app("/work-orders/w1"));
    const picker = await screen.findByRole("combobox", { name: "Ajouter un technicien" });
    await waitFor(() => expect(within(picker).getByRole("option", { name: /Karim Trabelsi/ })).toBeInTheDocument());
    expect(within(picker).queryByRole("option", { name: /Amira Ben Salah/ })).not.toBeInTheDocument();
  });

  test("using more parts than in stock is stopped before calling the API", async () => {
    const backend = server(MANAGER, workOrderApi(workOrder({ status: "in_progress" }), {
      [`GET ${api("/work-orders/w1/interventions")}`]: () => json(200, [intervention()]),
      [`GET ${api("/work-orders/w1/interventions/i1/parts")}`]: () => json(200, []),
      [`GET ${api("/spare-parts")}`]: () => page([part({ id: "p2", part_number: "FLT-100", name: "Filtre", quantity_on_hand: 1 })]),
    }).handlers);
    renderApp(app("/work-orders/w1"));
    await user().click(await screen.findByRole("button", { name: "Pièce utilisée" }));
    const dialog = await screen.findByRole("dialog");
    const select = within(dialog).getByRole("combobox", { name: "Pièce" });
    await waitFor(() => expect(within(select).getByRole("option", { name: /FLT-100/ })).toBeInTheDocument());
    await user().selectOptions(select, "p2");
    const quantity = within(dialog).getByLabelText(/Quantité/);
    await user().clear(quantity);
    await user().type(quantity, "2");
    await user().click(within(dialog).getByRole("button", { name: "Pièce utilisée" }));
    expect(await within(dialog).findByText(/Stock insuffisant/)).toBeInTheDocument();
    expect(backend.find("POST", api("/work-orders/w1/interventions/i1/parts"))).toHaveLength(0);
  });

  test("correcting an intervention's start keeps the minutes typed in", async () => {
    const backend = server(MANAGER, workOrderApi(workOrder({ status: "in_progress" }), {
      [`GET ${api("/work-orders/w1/interventions")}`]: () => json(200, [intervention()]),
      [`GET ${api("/work-orders/w1/interventions/i1/parts")}`]: () => json(200, []),
      [`PATCH ${api("/work-orders/w1/interventions/i1")}`]: () => json(200, intervention()),
    }).handlers);
    renderApp(app("/work-orders/w1"));
    await user().click(await screen.findByRole("button", { name: "Modifier" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByLabelText(/^Début/)).toHaveValue("2026-12-02T09:00"); // Africa/Tunis
    fireEvent.change(within(dialog).getByLabelText(/^Début/), { target: { value: "2026-12-02T09:30" } });
    await user().click(within(dialog).getByRole("button", { name: "Enregistrer" }));
    await waitFor(() => expect(backend.find("PATCH", api("/work-orders/w1/interventions/i1"))[0]?.body).toEqual({
      started_at: "2026-12-02T08:30:00.000Z", labor_minutes: 45, work_performed: "Joint remplacé",
    }));
  });

  test("clearing an intervention's minutes lets the API derive them from the times", async () => {
    const backend = server(MANAGER, workOrderApi(workOrder({ status: "in_progress" }), {
      [`GET ${api("/work-orders/w1/interventions")}`]: () => json(200, [intervention({ completed_at: "2026-12-02T09:00:00Z" })]),
      [`GET ${api("/work-orders/w1/interventions/i1/parts")}`]: () => json(200, []),
      [`PATCH ${api("/work-orders/w1/interventions/i1")}`]: () => json(200, intervention()),
    }).handlers);
    renderApp(app("/work-orders/w1"));
    await user().click(await screen.findByRole("button", { name: "Modifier" }));
    const dialog = await screen.findByRole("dialog");
    await user().clear(within(dialog).getByLabelText(/Temps passé/));
    await user().click(within(dialog).getByRole("button", { name: "Enregistrer" }));
    await waitFor(() => expect(backend.find("PATCH", api("/work-orders/w1/interventions/i1"))).toHaveLength(1));
    const body = backend.find("PATCH", api("/work-orders/w1/interventions/i1"))[0]?.body as Record<string, unknown>;
    expect(body).not.toHaveProperty("labor_minutes");
    expect(body).toMatchObject({ started_at: "2026-12-02T08:00:00.000Z", work_performed: "Joint remplacé" });
  });

  test("editing interventions needs intervention.record", async () => {
    const noRecord = MANAGER.filter((p) => p !== "intervention.record");
    server(noRecord, workOrderApi(workOrder({ status: "in_progress" }), {
      [`GET ${api("/work-orders/w1/interventions")}`]: () => json(200, [intervention()]),
      [`GET ${api("/work-orders/w1/interventions/i1/parts")}`]: () => json(200, []),
    }).handlers);
    renderApp(app("/work-orders/w1"));
    expect(await screen.findByText("Joint remplacé")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Modifier" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Pièce utilisée" })).not.toBeInTheDocument();
  });

  test("the chosen part stays selected and checked after a new search", async () => {
    const filter = part({ id: "p2", part_number: "FLT-100", name: "Filtre", quantity_on_hand: 1 });
    const backend = server(MANAGER, workOrderApi(workOrder({ status: "in_progress" }), {
      [`GET ${api("/work-orders/w1/interventions")}`]: () => json(200, [intervention()]),
      [`GET ${api("/work-orders/w1/interventions/i1/parts")}`]: () => json(200, []),
      [`GET ${api("/spare-parts")}`]: ({ query }) => page(query.get("search") ? [part()] : [filter]),
    }).handlers);
    renderApp(app("/work-orders/w1"));
    await user().click(await screen.findByRole("button", { name: "Pièce utilisée" }));
    const dialog = await screen.findByRole("dialog");
    const select = within(dialog).getByRole("combobox", { name: "Pièce" });
    await waitFor(() => expect(within(select).getByRole("option", { name: /FLT-100/ })).toBeInTheDocument());
    await user().selectOptions(select, "p2");
    await user().type(within(dialog).getByLabelText(/Rechercher une pièce/), "roulement");
    await waitFor(() => expect(within(select).getByRole("option", { name: /BRG-6205/ })).toBeInTheDocument());
    expect(select).toHaveValue("p2");
    const quantity = within(dialog).getByLabelText(/Quantité/);
    await user().clear(quantity);
    await user().type(quantity, "2");
    await user().click(within(dialog).getByRole("button", { name: "Pièce utilisée" }));
    expect(await within(dialog).findByText(/Stock insuffisant/)).toBeInTheDocument();
    expect(backend.find("POST", api("/work-orders/w1/interventions/i1/parts"))).toHaveLength(0);
  });

  test("a generated preventive order shows its plan due date", async () => {
    server(MANAGER, workOrderApi(workOrder({ work_type: "preventive", plan_id: "pl1", plan_due_date: "2026-12-20",
      due_at: "2026-12-20T23:00:00Z" })).handlers);
    renderApp(app("/work-orders/w1"));
    expect(await screen.findByText(/WO-2026-000001/)).toBeInTheDocument();
    expect(screen.getAllByText("20 déc. 2026").length).toBeGreaterThan(0);
    expect(screen.queryByText(/21 déc/)).not.toBeInTheDocument();
  });
});

// ------------------------------------------------------------------------ plans

describe("preventive plans", () => {
  test("the due-soon filter asks for plans due within 7 days", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date("2026-12-06T10:00:00Z"));
    const backend = server(MANAGER, { [`GET ${api("/maintenance-plans")}`]: () => page([plan()]) });
    renderApp(app("/plans"));
    expect(await screen.findByRole("link", { name: "Vidange mensuelle" })).toBeInTheDocument();
    await user().click(screen.getByLabelText(/À échéance sous 7 jours/));
    await waitFor(() => expect(backend.find("GET", api("/maintenance-plans")).at(-1)?.query.get("due_before"))
      .toBe("2026-12-13"));
    vi.useRealTimers();
  });

  test("generating the next occurrence calls the API; delete disappears once it has work orders", async () => {
    let current = plan();
    const backend = server(MANAGER, {
      [`GET ${api("/maintenance-plans/pl1")}`]: () => json(200, current),
      [`GET ${api("/work-orders")}`]: () => page([workOrder({ work_type: "preventive", plan_id: "pl1",
        plan_due_date: "2026-12-20", reference: "WO-2026-000003" })]),
      [`POST ${api("/maintenance-plans/pl1/generate")}`]: () => {
        current = { ...current, next_due_date: "2027-01-20", work_order_count: 1 };
        return json(200, { generated: [{ plan_id: "pl1", due_date: "2026-12-20", work_order_id: "w1",
          reference: "WO-2026-000003", created: true }], skipped_overdue: 0, next_due_dates: { pl1: "2027-01-20" } });
      },
    });
    renderApp(app("/plans/pl1"));
    expect(await screen.findByRole("button", { name: "Supprimer" })).toBeInTheDocument();
    await user().click(screen.getByRole("button", { name: "Générer la prochaine échéance" }));
    const dialog = await screen.findByRole("dialog");
    await user().click(within(dialog).getByRole("button", { name: "Générer" }));
    await waitFor(() => expect(backend.find("POST", api("/maintenance-plans/pl1/generate"))).toHaveLength(1));
    expect(await screen.findByText(/WO-2026-000003/)).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByRole("button", { name: "Supprimer" })).not.toBeInTheDocument());
  });

  test("creating a plan posts its schedule, technician and checklist", async () => {
    const backend = server(MANAGER, {
      ...peopleHandlers,
      [`GET ${api("/equipment")}`]: () => page([equipment()]),
      [`POST ${api("/maintenance-plans")}`]: () => json(201, plan()),
      [`GET ${api("/maintenance-plans/pl1")}`]: () => json(200, plan()),
    });
    const router = renderApp(app("/plans/new?equipment_id=e1"));
    const name = await screen.findByPlaceholderText("Ex. : Vidange et contrôle mensuel");
    await user().type(name, "Vidange mensuelle");
    const interval = screen.getByLabelText(/Intervalle/);
    await user().clear(interval);
    await user().type(interval, "0");
    await user().click(screen.getByRole("button", { name: "Créer le plan" }));
    expect(backend.find("POST", api("/maintenance-plans"))).toHaveLength(0);
    await user().clear(interval);
    await user().type(interval, "2");
    fireEvent.change(screen.getByLabelText(/Date de début/), { target: { value: "2026-11-20" } });
    const technician = screen.getByRole("combobox", { name: "Technicien assigné" });
    await waitFor(() => expect(within(technician).getByRole("option", { name: /Karim Trabelsi/ })).toBeInTheDocument());
    await user().selectOptions(technician, "m2");
    await user().type(screen.getByPlaceholderText(/Nouvelle étape/), "Vidanger l'huile{Enter}");
    await user().click(screen.getByRole("button", { name: "Créer le plan" }));
    await waitFor(() => expect(router.state.location.pathname).toBe(app("/plans/pl1")));
    expect(backend.find("POST", api("/maintenance-plans"))[0]?.body).toEqual({
      equipment_id: "e1", name: "Vidange mensuelle", description: null, frequency: "monthly", interval_value: 2,
      start_date: "2026-11-20", next_due_date: null, assigned_membership_id: "m2",
      tasks: [{ description: "Vidanger l'huile" }],
    });
  });

  test("deleting a plan returns to the list without refetching the deleted plan", async () => {
    const backend = server(MANAGER, {
      [`GET ${api("/maintenance-plans/pl1")}`]: () => json(200, plan()),
      [`DELETE ${api("/maintenance-plans/pl1")}`]: () => json(204, undefined),
      [`GET ${api("/maintenance-plans")}`]: () => page([]),
    });
    const router = renderApp(app("/plans/pl1"));
    await user().click(await screen.findByRole("button", { name: "Supprimer" }));
    const dialog = await screen.findByRole("dialog");
    await user().click(within(dialog).getByRole("button", { name: "Supprimer" }));
    await waitFor(() => expect(router.state.location.pathname).toBe(app("/plans")));
    expect(backend.find("GET", api("/maintenance-plans/pl1"))).toHaveLength(1);
    expect(screen.queryByText(/introuvable/)).not.toBeInTheDocument();
  });

  test("a read-only role sees the plan without management actions", async () => {
    server(VIEWER, { [`GET ${api("/maintenance-plans/pl1")}`]: () => json(200, plan()) });
    renderApp(app("/plans/pl1"));
    expect(await screen.findByRole("heading", { name: "Vidange mensuelle" })).toBeInTheDocument();
    for (const name of ["Générer la prochaine échéance", "Désactiver", "Supprimer"]) {
      expect(screen.queryByRole("button", { name })).not.toBeInTheDocument();
    }
    expect(screen.queryByRole("link", { name: "Modifier" })).not.toBeInTheDocument();
  });
});
