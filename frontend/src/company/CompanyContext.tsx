import { useQuery } from "@tanstack/react-query";
import { createContext, useContext, type ReactNode } from "react";

import { api } from "../api/client";
import type { CompanyContext as Context } from "../api/types";

const LAST_COMPANY = "maintenai.lastCompany";

/** Remembers only the company id (not sensitive; access is re-verified by the API). */
export const lastCompany = {
  get: () => localStorage.getItem(LAST_COMPANY),
  set: (id: string) => localStorage.setItem(LAST_COMPANY, id),
  clear: () => localStorage.removeItem(LAST_COMPANY),
};

export interface CompanyState extends Context {
  /** True when the role grants every listed permission. UI hint only: the API enforces. */
  can: (...codes: string[]) => boolean;
}

const CompanyCtx = createContext<CompanyState | null>(null);

export function useCompanyContextQuery(companyId: string) {
  return useQuery({
    queryKey: ["company-context", companyId],
    queryFn: () => api<Context>(`/companies/${companyId}/context`),
    staleTime: 60_000,
  });
}

export function CompanyProvider({ context, children }: { context: Context; children: ReactNode }) {
  const granted = new Set(context.permissions);
  const value: CompanyState = { ...context, can: (...codes) => codes.every((c) => granted.has(c)) };
  return <CompanyCtx.Provider value={value}>{children}</CompanyCtx.Provider>;
}

export function useCompany(): CompanyState {
  const context = useContext(CompanyCtx);
  if (!context) throw new Error("useCompany outside CompanyProvider");
  return context;
}
