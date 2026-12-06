/** Inventory module: thin hooks over the spare-parts API. Stock is never edited here:
 * every change is a ledger movement, and the API (plus database triggers and checks) is
 * the authority for balances, permissions and the negative-stock rule. */
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { ApiError, api, download } from "../api/client";
import type {
  Dashboard,
  Page,
  SparePart,
  SparePartInput,
  StockTransaction,
  TransactionInput,
  WorkOrderSummary,
} from "../api/types";
import { useCompany } from "../company/CompanyContext";

export interface PartFilters {
  search?: string;
  low_stock?: boolean;
  include_archived?: boolean;
  limit: number;
  offset: number;
}

const base = (companyId: string) => `/companies/${companyId}/spare-parts`;

export const keys = {
  all: (companyId: string) => ["inventory", companyId] as const,
  list: (companyId: string, filters: PartFilters) => ["inventory", companyId, "list", filters] as const,
  one: (companyId: string, id: string) => ["inventory", companyId, "one", id] as const,
  ledger: (companyId: string, id: string, offset: number) => ["inventory", companyId, "ledger", id, offset] as const,
  lowStockCount: (companyId: string) => ["inventory", companyId, "low-stock-count"] as const,
  valuation: (companyId: string) => ["inventory", companyId, "valuation"] as const,
};

export function useParts(filters: PartFilters) {
  const { company } = useCompany();
  return useQuery({
    queryKey: keys.list(company.id, filters),
    queryFn: ({ signal }) => api<Page<SparePart>>(base(company.id), { query: { ...filters }, signal }),
    placeholderData: keepPreviousData,
  });
}

/** How many active parts are at or below their minimum (one-row page; only `total` is used). */
export function useLowStockCount() {
  const { company } = useCompany();
  return useQuery({
    queryKey: keys.lowStockCount(company.id),
    queryFn: ({ signal }) => api<Page<SparePart>>(base(company.id), { query: { low_stock: true, limit: 1 }, signal }),
    select: (page) => page.total,
  });
}

export function usePart(id: string) {
  const { company } = useCompany();
  return useQuery({
    queryKey: keys.one(company.id, id),
    queryFn: ({ signal }) => api<SparePart>(`${base(company.id)}/${id}`, { signal }),
  });
}

export const LEDGER_PAGE = 20;

export function useLedger(id: string, offset: number) {
  const { company } = useCompany();
  return useQuery({
    queryKey: keys.ledger(company.id, id, offset),
    queryFn: ({ signal }) => api<Page<StockTransaction>>(`${base(company.id)}/${id}/transactions`,
      { query: { limit: LEDGER_PAGE, offset }, signal }),
    placeholderData: keepPreviousData,
  });
}

/** Company-wide stock figures. They come from the dashboard endpoint (`analytics.view`):
 * the spare-parts API has no totals of its own. */
export function useValuation(enabled: boolean) {
  const { company } = useCompany();
  return useQuery({
    queryKey: keys.valuation(company.id),
    queryFn: ({ signal }) => api<Dashboard>(`/companies/${company.id}/dashboard`, { signal }),
    select: (dashboard) => dashboard.inventory,
    enabled,
  });
}

/** Open work orders matching a reference or title, for linking a return. */
export function useWorkOrderSearch(search: string, enabled: boolean) {
  const { company } = useCompany();
  return useQuery({
    queryKey: ["work-orders", company.id, "pick", search],
    queryFn: ({ signal }) => api<Page<WorkOrderSummary>>(`/companies/${company.id}/work-orders`,
      { query: { search: search || undefined, limit: 10 }, signal }),
    enabled,
    staleTime: 30_000,
    placeholderData: keepPreviousData,
  });
}

/** Writes refresh every inventory view of the company (lists, details, ledgers, totals). */
function useInvalidate() {
  const queryClient = useQueryClient();
  const { company } = useCompany();
  return () => Promise.all([
    queryClient.invalidateQueries({ queryKey: keys.all(company.id) }),
    queryClient.invalidateQueries({ queryKey: ["dashboard", company.id] }),
  ]);
}

export function useSavePart(id?: string) {
  const { company } = useCompany();
  const invalidate = useInvalidate();
  return useMutation({
    mutationFn: (body: Partial<SparePartInput>) =>
      id
        ? api<SparePart>(`${base(company.id)}/${id}`, { method: "PATCH", body })
        : api<SparePart>(base(company.id), { method: "POST", body }),
    onSuccess: invalidate,
  });
}

export function usePartAction(id: string) {
  const { company } = useCompany();
  const invalidate = useInvalidate();
  return useMutation({
    mutationFn: (action: "archive" | "restore") =>
      api<SparePart>(`${base(company.id)}/${id}/${action}`, { method: "POST" }),
    onSuccess: invalidate,
  });
}

export function useRecordMovement(id: string) {
  const { company } = useCompany();
  const invalidate = useInvalidate();
  return useMutation({
    mutationFn: (body: TransactionInput) =>
      api<StockTransaction>(`${base(company.id)}/${id}/transactions`, { method: "POST", body }),
    onSuccess: invalidate,
    // A refusal (e.g. insufficient stock, archived part) means our copy of the part may be stale.
    onError: (err) => { if (err instanceof ApiError && err.status === 409) void invalidate(); },
  });
}

export function exportStock(companyId: string, includeArchived: boolean) {
  return download(`/companies/${companyId}/reports/spare-parts.csv`, { include_archived: includeArchived });
}
