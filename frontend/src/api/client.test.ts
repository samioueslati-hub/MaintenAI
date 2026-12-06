import { afterEach, beforeEach, vi } from "vitest";

import { ApiError, api, clearSession, hasSession, refreshSession, storeTokens } from "./client";

const future = () => new Date(Date.now() + 15 * 60_000).toISOString();
const tokens = (n: number) => ({ access_token: `at-${n}`, expires_at: future(), csrf_token: `csrf-${n}` });
const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

let fetchMock: ReturnType<typeof vi.fn>;

beforeEach(() => {
  fetchMock = vi.fn();
  vi.stubGlobal("fetch", fetchMock);
  clearSession();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

const calls = () => fetchMock.mock.calls.map(([url, init]) => [url, (init as RequestInit).headers] as const);

test("sends the bearer token and parses JSON", async () => {
  storeTokens(tokens(1));
  fetchMock.mockResolvedValueOnce(json(200, { ok: true }));
  await expect(api("/me")).resolves.toEqual({ ok: true });
  expect(calls()[0]).toEqual(["/api/v1/me", expect.objectContaining({ Authorization: "Bearer at-1" })]);
});

test("renews once on 401 and retries with the new token", async () => {
  storeTokens(tokens(1));
  fetchMock
    .mockResolvedValueOnce(json(401, { code: "not_authenticated", detail: "x" }))
    .mockResolvedValueOnce(json(200, tokens(2)))
    .mockResolvedValueOnce(json(200, { ok: true }));
  await expect(api("/me")).resolves.toEqual({ ok: true });
  expect(calls()[1]).toEqual(["/api/v1/auth/refresh", { "X-CSRF-Token": "csrf-1" }]);
  expect(calls()[2]?.[1]).toEqual(expect.objectContaining({ Authorization: "Bearer at-2" }));
});

test("concurrent refreshes share one rotation", async () => {
  document.cookie = "mai_csrf=cookie-csrf; path=/";
  let resolve!: (r: Response) => void;
  fetchMock.mockReturnValueOnce(new Promise<Response>((r) => (resolve = r)));
  const a = refreshSession();
  const b = refreshSession();
  resolve(json(200, tokens(3)));
  await expect(Promise.all([a, b])).resolves.toEqual([true, true]);
  expect(fetchMock).toHaveBeenCalledTimes(1);
  expect(calls()[0]).toEqual(["/api/v1/auth/refresh", { "X-CSRF-Token": "cookie-csrf" }]);
});

test("a refresh conflict (another tab rotated) is retried once", async () => {
  document.cookie = "mai_csrf=c1; path=/";
  fetchMock.mockResolvedValueOnce(json(409, { code: "refresh_conflict" }))
    .mockResolvedValueOnce(json(200, tokens(4)));
  await expect(refreshSession()).resolves.toBe(true);
  expect(fetchMock).toHaveBeenCalledTimes(2);
});

test("no CSRF cookie means no session to restore (no request)", async () => {
  await expect(refreshSession()).resolves.toBe(false);
  expect(fetchMock).not.toHaveBeenCalled();
});

test("problem+json errors become ApiError and a dead session is cleared", async () => {
  storeTokens(tokens(1));
  fetchMock.mockResolvedValueOnce(json(403, { code: "permission_denied", detail: "Nope", status: 403 }));
  await expect(api("/x")).rejects.toMatchObject({ status: 403, code: "permission_denied" });

  fetchMock.mockResolvedValueOnce(json(401, { code: "not_authenticated" }))
    .mockResolvedValueOnce(json(401, { code: "invalid_session" }));
  const error = await api("/x").catch((e: unknown) => e);
  expect(error).toBeInstanceOf(ApiError);
  expect(hasSession()).toBe(false);
});
