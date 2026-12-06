import { useQueryClient } from "@tanstack/react-query";
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";

import { api, logoutRequest, refreshSession, setSessionLostHandler, storeTokens } from "../api/client";
import type { LoginResponse, User } from "../api/types";

type Status = "restoring" | "signed-out" | "signed-in";

interface AuthState {
  status: Status;
  user: User | null;
  /** True when the session ended on its own (expired/revoked), to explain the redirect. */
  expired: boolean;
  login: (email: string, password: string) => Promise<void>;
  logout: () => Promise<void>;
}

const AuthContext = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const [status, setStatus] = useState<Status>("restoring");
  const [user, setUser] = useState<User | null>(null);
  const [expired, setExpired] = useState(false);

  const signOutLocally = useCallback(
    (sessionExpired: boolean) => {
      setUser(null);
      setStatus("signed-out");
      setExpired(sessionExpired);
      queryClient.clear(); // never show one user's cached data to the next
    },
    [queryClient],
  );

  // Restore the session from the refresh cookie after a reload.
  useEffect(() => {
    let cancelled = false;
    void (async () => {
      const restored = await refreshSession();
      if (cancelled) return;
      if (!restored) {
        setStatus("signed-out");
        return;
      }
      try {
        const me = await api<User>("/me");
        if (!cancelled) {
          setUser(me);
          setStatus("signed-in");
        }
      } catch {
        if (!cancelled) setStatus("signed-out");
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    setSessionLostHandler(() => signOutLocally(true));
    return () => setSessionLostHandler(null);
  }, [signOutLocally]);

  const login = useCallback(async (email: string, password: string) => {
    const response = await api<LoginResponse>("/auth/login", {
      method: "POST",
      body: { email, password },
      auth: false,
    });
    storeTokens(response);
    setUser(response.user);
    setExpired(false);
    setStatus("signed-in");
  }, []);

  const logout = useCallback(async () => {
    await logoutRequest().catch(() => undefined);
    signOutLocally(false);
  }, [signOutLocally]);

  const value = useMemo(() => ({ status, user, expired, login, logout }), [status, user, expired, login, logout]);
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthState {
  const context = useContext(AuthContext);
  if (!context) throw new Error("useAuth outside AuthProvider");
  return context;
}
