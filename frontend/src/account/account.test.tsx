import { QueryClient } from "@tanstack/react-query";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, vi } from "vitest";

import { clearSession, hasSession } from "../api/client";
import { lastCompany } from "../company/CompanyContext";
import { COMPANY_ID, VIEWER, json, renderApp, server, type Call } from "../test/harness";

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  clearSession();
  lastCompany.clear();
});

const user = () => userEvent.setup();
const CURRENT = "ancien-secret-1";
const NEXT = "nouveau-secret-2";

const fields = async () => ({
  current: await screen.findByLabelText(/Mot de passe actuel/),
  next: screen.getByLabelText(/^Nouveau mot de passe/),
  confirm: screen.getByLabelText(/Confirmer le nouveau mot de passe/),
  submit: screen.getByRole("button", { name: "Changer le mot de passe" }),
});

async function fill(current: string, next: string, confirm = next) {
  const f = await fields();
  if (current) await user().type(f.current, current);
  if (next) await user().type(f.next, next);
  if (confirm) await user().type(f.confirm, confirm);
  await user().click(f.submit);
  return f;
}

describe("my account", () => {
  test("is reachable by any signed-in user, without a company or permission", async () => {
    server([]);
    const router = renderApp("/account");
    expect(await screen.findByRole("heading", { name: "Mon compte" })).toBeInTheDocument();
    expect(screen.getByText("a@example.com")).toBeInTheDocument();
    expect(router.state.location.pathname).toBe("/account");
  });

  test("is linked from the sidebar for a view-only role", async () => {
    server(VIEWER, { [`GET /companies/${COMPANY_ID}/dashboard`]: () => json(403, { code: "permission_denied" }) });
    renderApp(`/c/${COMPANY_ID}/equipment/scan`);
    expect(await screen.findByRole("link", { name: "Mon compte" })).toHaveAttribute("href", "/account");
  });

  test("requires every field", async () => {
    const api = server([]);
    renderApp("/account");
    await fill("", "", "");
    expect(await screen.findAllByText("Champ obligatoire.")).toHaveLength(3);
    expect(api.find("POST", "/me/password")).toHaveLength(0);
  });

  test("enforces the 10–128 length bounds and whitespace rule", async () => {
    const api = server([]);
    renderApp("/account");
    const f = await fill(CURRENT, "a".repeat(9));
    expect(await screen.findByText("10 caractères au minimum.")).toBeInTheDocument();

    await user().clear(f.next);
    await user().clear(f.confirm);
    await user().click(f.next);
    await user().paste("a".repeat(129));
    await user().click(f.confirm);
    await user().paste("a".repeat(129));
    await user().click(f.submit);
    expect(await screen.findByText("128 caractères au maximum.")).toBeInTheDocument();

    await user().clear(f.next);
    await user().clear(f.confirm);
    await user().type(f.next, " espace-devant");
    await user().type(f.confirm, " espace-devant");
    await user().click(f.submit);
    expect(await screen.findByText("Pas d'espace au début ni à la fin.")).toBeInTheDocument();
    expect(api.find("POST", "/me/password")).toHaveLength(0);
  });

  test("accepts exactly 10 and 128 characters", async () => {
    const api = server([], { "POST /me/password": () => json(204, undefined) });
    renderApp("/account");
    await fill(CURRENT, "b".repeat(10));
    await screen.findByText(/Mot de passe modifié/);
    const f = await fields();
    await user().type(f.current, CURRENT);
    await user().click(f.next);
    await user().paste("c".repeat(128));
    await user().click(f.confirm);
    await user().paste("c".repeat(128));
    await user().click(f.submit);
    await waitFor(() => expect(api.find("POST", "/me/password")).toHaveLength(2));
    expect(api.find("POST", "/me/password").map((c) => (c.body as { new_password: string }).new_password.length))
      .toEqual([10, 128]);
  });

  test("catches a mismatched confirmation and an unchanged password", async () => {
    const api = server([]);
    renderApp("/account");
    const f = await fill(CURRENT, NEXT, `${NEXT}x`);
    expect(await screen.findByText("Les deux mots de passe ne correspondent pas.")).toBeInTheDocument();
    await user().clear(f.next);
    await user().clear(f.confirm);
    await user().type(f.next, CURRENT);
    await user().type(f.confirm, CURRENT);
    await user().click(f.submit);
    expect(await screen.findByText("Le nouveau mot de passe doit être différent de l'actuel.")).toBeInTheDocument();
    expect(api.find("POST", "/me/password")).toHaveLength(0);
  });

  test("changes the password, clears the fields and says other sessions were signed out", async () => {
    const api = server([], { "POST /me/password": () => json(204, undefined) });
    renderApp("/account");
    const f = await fill(CURRENT, NEXT);
    expect(await screen.findByText(/Vos autres sessions ont été déconnectées/)).toBeInTheDocument();
    expect(api.find("POST", "/me/password").map((c) => c.body))
      .toEqual([{ current_password: CURRENT, new_password: NEXT }]);
    expect(f.current).toHaveValue("");
    expect(f.next).toHaveValue("");
    expect(f.confirm).toHaveValue("");
    expect(hasSession()).toBe(true); // this device stays signed in
    // Nothing sensitive is kept in browser storage.
    const stored = JSON.stringify({ ...localStorage }) + JSON.stringify({ ...sessionStorage });
    expect(stored).not.toContain(CURRENT);
    expect(stored).not.toContain(NEXT);
  });

  test("shows a wrong current password on its field", async () => {
    server([], { "POST /me/password": () => json(403, { code: "invalid_current_password", detail: "x" }) });
    renderApp("/account");
    const f = await fill(CURRENT, NEXT);
    expect(await screen.findByText("Mot de passe actuel incorrect.")).toBeInTheDocument();
    expect(f.current).toHaveValue("");
    expect(f.current).toHaveAttribute("aria-invalid", "true");
    expect(hasSession()).toBe(true);
  });

  test("shows the rate-limit message on 429", async () => {
    server([], { "POST /me/password": () => json(429, { code: "rate_limited", detail: "x" }) });
    renderApp("/account");
    await fill(CURRENT, NEXT);
    expect(await screen.findByText("Trop de tentatives. Patientez avant de réessayer.")).toBeInTheDocument();
  });

  test("ignores a second submit while changing", async () => {
    let release: () => void = () => undefined;
    const api = server([], {
      "POST /me/password": () => new Promise<Response>((resolve) => { release = () => resolve(json(204, undefined)); }),
    });
    renderApp("/account");
    await fill(CURRENT, NEXT);
    const busy = await screen.findByRole("button", { name: "Modification…" });
    expect(busy).toBeDisabled();
    await user().click(busy);
    release();
    await screen.findByText(/Mot de passe modifié/);
    expect(api.find("POST", "/me/password")).toHaveLength(1);
  });
});

describe("sign out everywhere", () => {
  test("asks for confirmation, and cancelling keeps the session", async () => {
    const api = server([]);
    renderApp("/account");
    await user().click(await screen.findByRole("button", { name: "Se déconnecter partout" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText(/y compris celle-ci/)).toBeInTheDocument();
    await user().click(within(dialog).getByRole("button", { name: "Annuler" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(api.find("POST", "/auth/logout-all")).toHaveLength(0);
    expect(hasSession()).toBe(true);
  });

  test("on success clears the session and the cache, then shows the login page", async () => {
    const clear = vi.spyOn(QueryClient.prototype, "clear");
    lastCompany.set(COMPANY_ID);
    const api = server([], { "POST /auth/logout-all": () => json(204, undefined) });
    const router = renderApp("/account");
    await user().click(await screen.findByRole("button", { name: "Se déconnecter partout" }));
    await user().click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Se déconnecter partout" }));

    expect(await screen.findByText(/déconnecté de tous vos appareils/)).toBeInTheDocument();
    expect(router.state.location.pathname).toBe("/login");
    expect(api.find("POST", "/auth/logout-all")).toHaveLength(1);
    expect(clear).toHaveBeenCalled();
    expect(hasSession()).toBe(false);
    expect(lastCompany.get()).toBeNull();
    expect(screen.queryByText("a@example.com")).not.toBeInTheDocument();
  });

  test("on failure keeps the session and shows the error", async () => {
    const clear = vi.spyOn(QueryClient.prototype, "clear");
    const api = server([], { "POST /auth/logout-all": () => json(500, {}) });
    const router = renderApp("/account");
    await user().click(await screen.findByRole("button", { name: "Se déconnecter partout" }));
    const dialog = await screen.findByRole("dialog");
    await user().click(within(dialog).getByRole("button", { name: "Se déconnecter partout" }));
    expect(await within(dialog).findByText("Une erreur est survenue. Réessayez.")).toBeInTheDocument();
    expect(api.find("POST", "/auth/logout-all")).toHaveLength(1);
    expect(router.state.location.pathname).toBe("/account");
    expect(hasSession()).toBe(true);
    expect(clear).not.toHaveBeenCalled();
    expect(screen.getByText("a@example.com")).toBeInTheDocument();
  });

  test("ignores a second confirmation while signing out", async () => {
    let release: () => void = () => undefined;
    const api = server([], {
      "POST /auth/logout-all": (_: Call) => new Promise<Response>((resolve) => { release = () => resolve(json(204, undefined)); }),
    });
    const router = renderApp("/account");
    await user().click(await screen.findByRole("button", { name: "Se déconnecter partout" }));
    const dialog = await screen.findByRole("dialog");
    await user().click(within(dialog).getByRole("button", { name: "Se déconnecter partout" }));
    const busy = await within(dialog).findByRole("button", { name: "Déconnexion…" });
    expect(busy).toBeDisabled();
    await user().click(busy);
    release();
    await waitFor(() => expect(router.state.location.pathname).toBe("/login"));
    expect(api.find("POST", "/auth/logout-all")).toHaveLength(1);
  });
});
