import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, vi } from "vitest";

import { clearSession } from "../api/client";
import type { EquipmentDocument } from "../api/types";
import { COMPANY_ID, MANAGER, VIEWER, appPath, eq, equipment, json, renderApp, server } from "../test/harness";
import { MAX_DOCUMENT_BYTES, checkFile, formatBytes } from "./files";
import { parseQrPayload } from "./qr";

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  clearSession();
});

const user = () => userEvent.setup({ applyAccept: false });
const TOKEN = "tok_ABCDEFGHIJKLMNOPQRSTUVWX";

function doc(overrides: Partial<EquipmentDocument> = {}): EquipmentDocument {
  return {
    id: "doc1", equipment_id: "e1", file_name: "manuel.pdf", content_type: "application/pdf", size_bytes: 2_621_440,
    document_type: "manual", uploaded_by_membership_id: "m1", created_at: "2026-01-03T00:00:00Z",
    updated_at: "2026-01-03T00:00:00Z", ...overrides,
  };
}

function file(name: string, size = 10, type = "application/pdf") {
  const f = new File(["%PDF-1.7"], name, { type });
  Object.defineProperty(f, "size", { value: size });
  return f;
}

describe("documents", () => {
  async function openDocuments(handlers = {}) {
    const api = server(MANAGER, {
      [`GET ${eq("/e1")}`]: () => json(200, equipment({ document_count: 1 })),
      [`GET ${eq("/e1/documents")}`]: () => json(200, [doc()]),
      ...handlers,
    });
    renderApp(appPath("/e1?tab=documents"));
    await screen.findByText("manuel.pdf");
    return api;
  }

  test("lists documents with type, readable size and no storage details", async () => {
    await openDocuments();
    expect(screen.getByText(/Manuel · 2,5 Mo/)).toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/storage|key/i);
  });

  test("rejects unsupported, empty and oversized files before any upload", async () => {
    const api = await openDocuments();
    const u = user();
    const input = screen.getByLabelText("Fichier");
    const submit = screen.getByRole("button", { name: "Ajouter un document" });

    await u.upload(input, file("outil.exe"));
    expect(screen.getByRole("alert")).toHaveTextContent("Format non pris en charge.");
    expect(submit).toBeDisabled();
    await u.upload(input, file("vide.pdf", 0));
    expect(screen.getByRole("alert")).toHaveTextContent("Le fichier est vide.");
    await u.upload(input, file("gros.pdf", MAX_DOCUMENT_BYTES + 1));
    expect(screen.getByRole("alert")).toHaveTextContent("Fichier trop volumineux (25 Mo maximum).");
    expect(api.find("POST", eq("/e1/documents"))).toHaveLength(0);
  });

  test("uploads as multipart with the document type; server refusals are shown", async () => {
    let refuse = true;
    const api = await openDocuments({
      [`POST ${eq("/e1/documents")}`]: () => (refuse
        ? json(415, { code: "unsupported_file_type", detail: "x" })
        : json(201, doc({ id: "doc2", file_name: "plan.pdf", document_type: "drawing" }))),
    });
    const u = user();
    await u.upload(screen.getByLabelText("Fichier"), file("plan.pdf"));
    await u.selectOptions(screen.getByLabelText("Type de document"), "drawing");
    await u.click(screen.getByRole("button", { name: "Ajouter un document" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("contenu ne correspondant pas à l'extension");

    refuse = false;
    await u.click(screen.getByRole("button", { name: "Ajouter un document" }));
    expect(await screen.findByText("Document « plan.pdf » ajouté.")).toBeInTheDocument();
    const body = api.find("POST", eq("/e1/documents"))[1]?.body as FormData;
    expect(body).toBeInstanceOf(FormData);
    expect(body.get("document_type")).toBe("drawing");
    expect((body.get("file") as File).name).toBe("plan.pdf");
    const headers = api.fetchMock.mock.calls.at(-3)?.[1]?.headers as Record<string, string> | undefined;
    expect(headers?.["Content-Type"]).toBeUndefined(); // the browser sets the multipart boundary
  });

  test("downloads through the authenticated endpoint with the server's file name", async () => {
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
    const api = await openDocuments({
      [`GET ${eq("/e1/documents/doc1/content")}`]: () => new Response("%PDF", {
        status: 200, headers: { "Content-Disposition": 'attachment; filename="manuel.pdf"' },
      }),
    });
    await user().click(screen.getByRole("button", { name: /Télécharger manuel.pdf/ }));
    await waitFor(() => expect(click).toHaveBeenCalledTimes(1));
    const link = click.mock.contexts[0] as HTMLAnchorElement;
    expect(link.download).toBe("manuel.pdf");
    const call = api.fetchMock.mock.calls.find(([url]) => String(url).endsWith("/documents/doc1/content"));
    expect((call?.[1]?.headers as Record<string, string>).Authorization).toBe("Bearer at");
  });

  test("a missing file is reported", async () => {
    await openDocuments({
      [`GET ${eq("/e1/documents/doc1/content")}`]: () => json(404, { code: "document_file_missing", detail: "x" }),
    });
    await user().click(screen.getByRole("button", { name: /Télécharger manuel.pdf/ }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Le fichier de ce document est indisponible.");
  });

  test("renames and deletes after confirmation", async () => {
    const api = await openDocuments({
      [`PATCH ${eq("/e1/documents/doc1")}`]: () => json(422, { code: "file_extension_change", detail: "x" }),
      [`DELETE ${eq("/e1/documents/doc1")}`]: () => new Response(null, { status: 204 }),
    });
    const u = user();
    await u.click(screen.getByRole("button", { name: "Renommer manuel.pdf" }));
    const dialog = await screen.findByRole("dialog");
    const name = within(dialog).getByLabelText("Nom du fichier");
    await u.clear(name);
    await u.type(name, "manuel.exe");
    await u.click(within(dialog).getByRole("button", { name: "Enregistrer" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("garder le même type de fichier");
    expect(api.find("PATCH", eq("/e1/documents/doc1"))[0]?.body).toEqual({ file_name: "manuel.exe" });
    await u.click(within(dialog).getByRole("button", { name: "Annuler" }));

    await u.click(screen.getByRole("button", { name: "Supprimer manuel.pdf" }));
    const confirm = await screen.findByRole("dialog");
    expect(within(confirm).getByText(/irréversible/)).toBeInTheDocument();
    await u.click(within(confirm).getByRole("button", { name: "Supprimer" }));
    await waitFor(() => expect(api.find("DELETE", eq("/e1/documents/doc1"))).toHaveLength(1));
    expect(await screen.findByText("Document supprimé.")).toBeInTheDocument();
  });

  test("archived equipment accepts no new documents", async () => {
    server(MANAGER, {
      [`GET ${eq("/e1")}`]: () => json(200, equipment({ archived_at: "2026-02-01T00:00:00Z" })),
      [`GET ${eq("/e1/documents")}`]: () => json(200, []),
    });
    renderApp(appPath("/e1?tab=documents"));
    expect(await screen.findByText("Aucun document pour cet équipement.")).toBeInTheDocument();
    expect(screen.queryByLabelText("Fichier")).not.toBeInTheDocument();
  });
});

describe("QR codes", () => {
  test("shows the label image from the API and regenerates after confirmation", async () => {
    let token = TOKEN;
    const api = server(MANAGER, {
      [`GET ${eq("/e1")}`]: () => json(200, equipment({ qr_token: token })),
      [`GET ${eq("/e1/qr")}`]: () => new Response("<svg/>", { status: 200, headers: { "Content-Type": "image/svg+xml" } }),
      [`POST ${eq("/e1/qr/regenerate")}`]: () => {
        token = "tok_NEWNEWNEWNEWNEWNEWNEWNE";
        return json(200, equipment({ qr_token: token }));
      },
    });
    renderApp(appPath("/e1?tab=qr"));
    expect(await screen.findByRole("img", { name: "QR code de l'équipement CMP-01" })).toHaveAttribute("src", expect.stringMatching(/^blob:/));
    expect(api.find("GET", eq("/e1/qr"))[0]?.query.get("format")).toBe("svg");
    expect(document.body.textContent).not.toContain(TOKEN); // the token itself is never displayed

    const u = user();
    await u.click(screen.getByRole("button", { name: /Régénérer le QR code/ }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText(/ne fonctionneront plus/)).toBeInTheDocument();
    await u.click(within(dialog).getByRole("button", { name: "Régénérer le QR code" }));
    expect(await screen.findByText(/Nouveau QR code généré/)).toBeInTheDocument();
    await waitFor(() => expect(api.find("GET", eq("/e1/qr"))).toHaveLength(2)); // new image fetched
  });

  test("manual lookup resolves the scanned link through the API and opens the equipment", async () => {
    const api = server(VIEWER, {
      [`GET ${eq(`/by-qr/${TOKEN}`)}`]: () => json(200, equipment()),
      [`GET ${eq("/e1")}`]: () => json(200, equipment()),
    });
    const router = renderApp(appPath("/scan"));
    const u = user();
    await u.type(await screen.findByLabelText(/Contenu du QR code/),
      `https://app.example.com/scan/${COMPANY_ID}/${TOKEN}`);
    await u.click(screen.getByRole("button", { name: "Rechercher" }));
    await waitFor(() => expect(router.state.location.pathname).toBe(appPath("/e1")));
    expect(api.find("GET", eq(`/by-qr/${TOKEN}`))).toHaveLength(1);
  });

  test("invalid, unknown and other-company codes are explained without leaking anything", async () => {
    const api = server(VIEWER, {
      [`GET ${eq(`/by-qr/${TOKEN}`)}`]: () => json(404, { code: "equipment_not_found", detail: "x" }),
    });
    renderApp(appPath("/scan"));
    const u = user();
    const input = await screen.findByLabelText(/Contenu du QR code/);
    const go = () => u.click(screen.getByRole("button", { name: "Rechercher" }));

    await u.type(input, "javascript:alert(1)");
    await go();
    expect(screen.getByRole("alert")).toHaveTextContent("n'est pas un QR code MaintenAI valide");

    await u.clear(input);
    await u.type(input, TOKEN);
    await go();
    expect(await screen.findByRole("alert")).toHaveTextContent("Aucun équipement de cette entreprise");

    await u.clear(input);
    await u.type(input, `MAINTENAI:EQ:22222222-2222-4222-8222-222222222222:${TOKEN}`);
    await go();
    expect(await screen.findByText(/appartient à une autre entreprise/)).toBeInTheDocument();
    expect(api.find("GET", eq(`/by-qr/${TOKEN}`))).toHaveLength(1); // not looked up in this company
  });

  test("the camera falls back to manual entry when unavailable", async () => {
    server(VIEWER);
    renderApp(appPath("/scan"));
    await user().click(await screen.findByRole("button", { name: /Activer la caméra/ }));
    expect(await screen.findByText(/caméra n'est pas disponible/)).toBeInTheDocument();
  });

  test("the printed deep link opens the equipment after verifying the company", async () => {
    const api = server(VIEWER, {
      [`GET ${eq(`/by-qr/${TOKEN}`)}`]: () => json(200, equipment()),
      [`GET ${eq("/e1")}`]: () => json(200, equipment()),
    });
    const router = renderApp(`/scan/${COMPANY_ID}/${TOKEN}`);
    await waitFor(() => expect(router.state.location.pathname).toBe(appPath("/e1")));
    expect(api.find("GET", `/companies/${COMPANY_ID}/context`).length).toBeGreaterThan(0);
  });
});

describe("sessions and navigation", () => {
  test("an expired or revoked session returns to the sign-in page", async () => {
    let revoked = false;
    server(MANAGER, {
      [`GET ${eq()}`]: () => (revoked ? json(401, { code: "invalid_session" }) : json(200, { items: [equipment()], total: 1,
        limit: 25, offset: 0 })),
      "POST /auth/refresh": () => (revoked ? json(401, { code: "invalid_session" })
        : json(200, { access_token: "at", expires_at: new Date(Date.now() + 9e5).toISOString(), csrf_token: "cs" })),
    });
    const router = renderApp(appPath());
    await screen.findByRole("table");
    revoked = true;
    await user().selectOptions(screen.getByLabelText("Statut"), "maintenance");
    await waitFor(() => expect(router.state.location.pathname).toBe("/login"));
    expect(await screen.findByText("Votre session a expiré. Reconnectez-vous.")).toBeInTheDocument();
  });

  test("the mobile menu opens and closes the navigation", async () => {
    server(VIEWER, { [`GET ${eq()}`]: () => json(200, { items: [], total: 0, limit: 25, offset: 0 }) });
    renderApp(appPath());
    const menu = await screen.findByRole("button", { name: /Menu/ });
    const aside = screen.getByRole("navigation", { name: "Navigation principale" }).closest("aside");
    expect(menu).toHaveAttribute("aria-expanded", "false");
    expect(aside).toHaveClass("hidden");
    await user().click(menu);
    expect(menu).toHaveAttribute("aria-expanded", "true");
    expect(aside).toHaveClass("flex");
    await user().click(within(aside!).getByRole("link", { name: "Équipements" }));
    expect(aside).toHaveClass("hidden"); // closes after navigating
  });
});

describe("helpers", () => {
  test("QR payloads", () => {
    expect(parseQrPayload(`https://x.test/scan/${COMPANY_ID}/${TOKEN}`)).toEqual({ companyId: COMPANY_ID, token: TOKEN });
    expect(parseQrPayload(`MAINTENAI:EQ:${COMPANY_ID}:${TOKEN}`)).toEqual({ companyId: COMPANY_ID, token: TOKEN });
    expect(parseQrPayload(` ${TOKEN} `)).toEqual({ companyId: null, token: TOKEN });
    expect(parseQrPayload(`https://x.test/scan/${COMPANY_ID}/${TOKEN}/../../admin`)).toBeNull();
    expect(parseQrPayload(`ftp://x.test/scan/${COMPANY_ID}/${TOKEN}`)).toBeNull();
    expect(parseQrPayload(`MAINTENAI:EQ:not-a-uuid:${TOKEN}`)).toBeNull();
    expect(parseQrPayload("short")).toBeNull();
    expect(parseQrPayload("<script>")).toBeNull();
  });

  test("file checks mirror the API's allowlist", () => {
    expect(checkFile(file("Plan.PDF"))).toBeNull();
    expect(checkFile(file("photo.jpeg"))).toBeNull();
    expect(checkFile(file("page.html"))).toBe("unsupported");
    expect(checkFile(file("image.svg"))).toBe("unsupported");
    expect(checkFile(file("sans-extension"))).toBe("unsupported");
    expect(formatBytes(1536)).toBe("1,5 Ko");
    expect(formatBytes(null)).toBe("—");
  });
});
