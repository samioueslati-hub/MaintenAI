import { useQueryClient } from "@tanstack/react-query";
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";

import { api, clearSession, logoutRequest, refreshSession, setSessionLostHandler, storeTokens } from "../api/client";
import type { LoginResponse, User } from "../api/types";
import { lastCompany } from "../company/CompanyContext";

type Status = "restoring" | "signed-out" | "signed-in";

interface AuthState {
  status: Status;
  user: User | null;
  /** True when the session ended on its own (expired/revoked), to explain the redirect. */
  expired: boolean;
  /** True after "sign out everywhere", to confirm it on the login page. */
  signedOutEverywhere: boolean;
  login: (email: string, password: string) => Promise<void>;
  logout: () => Promise<void>;
  /** Revokes every session of the user (POST /auth/logout-all). Throws, keeping this session, if it fails. */
  logoutEverywhere: () => Promise<void>;
}

const AuthContext = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const [status, setStatus] = useState<Status>("restoring");
  const [user, setUser] = useState<User | null>(null);
  const [expired, setExpired] = useState(false);
  const [signedOutEverywhere, setSignedOutEverywhere] = useState(false);

  const signOutLocally = useCallback(
    (sessionExpired: boolean, everywhere = false) => {
      setUser(null);
      setStatus("signed-out");
      setExpired(sessionExpired);
      setSignedOutEverywhere(everywhere);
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
    setSignedOutEverywhere(false);
    setStatus("signed-in");
  }, []);

  const logout = useCallback(async () => {
    await logoutRequest().catch(() => undefined);
    signOutLocally(false);
  }, [signOutLocally]);

  const logoutEverywhere = useCallback(async () => {
    await api<void>("/auth/logout-all", { method: "POST" }); // on failure nothing is cleared
    clearSession();
    lastCompany.clear();
    signOutLocally(false, true);
  }, [signOutLocally]);

  const value = useMemo(() => ({ status, user, expired, signedOutEverywhere, login, logout, logoutEverywhere }),
    [status, user, expired, signedOutEverywhere, login, logout, logoutEverywhere]);
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthState {
  const context = useContext(AuthContext);
  if (!context) throw new Error("useAuth outside AuthProvider");
  return context;
}
