/** Equipment module: thin hooks over the API. All rules (uniqueness, archive state,
 * permissions, file checks) are enforced by the API; the UI only mirrors them for feedback. */
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, download } from "../api/client";
import type {
  DocumentType,
  Equipment,
  EquipmentDocument,
  EquipmentHistory,
  EquipmentInput,
  Group,
  Page,
} from "../api/types";
import { useCompany } from "../company/CompanyContext";

export type GroupKind = "departments" | "equipment-categories";

export interface EquipmentFilters {
  search?: string;
  status?: string;
  criticality?: string;
  department_id?: string;
  category_id?: string;
  include_archived?: boolean;
  limit: number;
  offset: number;
}

const base = (companyId: string) => `/companies/${companyId}/equipment`;

export const keys = {
  all: (companyId: string) => ["equipment", companyId] as const,
  list: (companyId: string, filters: EquipmentFilters) => ["equipment", companyId, "list", filters] as const,
  one: (companyId: string, id: string) => ["equipment", companyId, "one", id] as const,
  documents: (companyId: string, id: string) => ["equipment", companyId, "documents", id] as const,
  history: (companyId: string, id: string, offset: number) => ["equipment", companyId, "history", id, offset] as const,
  groups: (companyId: string, kind: GroupKind, archived: boolean) => ["groups", companyId, kind, archived] as const,
};

export function useEquipmentList(filters: EquipmentFilters) {
  const { company } = useCompany();
  return useQuery({
    queryKey: keys.list(company.id, filters),
    queryFn: ({ signal }) => api<Page<Equipment>>(base(company.id), { query: { ...filters }, signal }),
    placeholderData: keepPreviousData,
  });
}

export function useEquipment(id: string) {
  const { company } = useCompany();
  return useQuery({
    queryKey: keys.one(company.id, id),
    queryFn: ({ signal }) => api<Equipment>(`${base(company.id)}/${id}`, { signal }),
  });
}

export function useDocuments(id: string) {
  const { company } = useCompany();
  return useQuery({
    queryKey: keys.documents(company.id, id),
    queryFn: ({ signal }) => api<EquipmentDocument[]>(`${base(company.id)}/${id}/documents`, { signal }),
  });
}

export function useHistory(id: string, offset: number, enabled: boolean) {
  const { company } = useCompany();
  return useQuery({
    queryKey: keys.history(company.id, id, offset),
    queryFn: ({ signal }) => api<EquipmentHistory>(`${base(company.id)}/${id}/history`,
      { query: { limit: 20, offset }, signal }),
    enabled,
    placeholderData: keepPreviousData,
  });
}

export function useGroups(kind: GroupKind, includeArchived = false) {
  const { company } = useCompany();
  return useQuery({
    queryKey: keys.groups(company.id, kind, includeArchived),
    queryFn: ({ signal }) => api<Group[]>(`/companies/${company.id}/${kind}`,
      { query: { include_archived: includeArchived }, signal }),
    staleTime: 60_000,
  });
}

/** Writes refresh every equipment view of the company (lists, details, counts). */
function useInvalidate() {
  const queryClient = useQueryClient();
  const { company } = useCompany();
  return () => Promise.all([
    queryClient.invalidateQueries({ queryKey: keys.all(company.id) }),
    queryClient.invalidateQueries({ queryKey: ["groups", company.id] }),
  ]);
}

export function useSaveEquipment(id?: string) {
  const { company } = useCompany();
  const invalidate = useInvalidate();
  return useMutation({
    mutationFn: (body: Partial<EquipmentInput>) =>
      id
        ? api<Equipment>(`${base(company.id)}/${id}`, { method: "PATCH", body })
        : api<Equipment>(base(company.id), { method: "POST", body }),
    onSuccess: invalidate,
  });
}

export function useEquipmentAction(id: string) {
  const { company } = useCompany();
  const invalidate = useInvalidate();
  return useMutation({
    mutationFn: (action: "archive" | "restore" | "qr/regenerate") =>
      api<Equipment>(`${base(company.id)}/${id}/${action}`, { method: "POST" }),
    onSuccess: invalidate,
  });
}

export function useUploadDocument(id: string) {
  const { company } = useCompany();
  const invalidate = useInvalidate();
  return useMutation({
    mutationFn: ({ file, documentType }: { file: File; documentType: DocumentType }) => {
      const form = new FormData();
      form.append("file", file);
      form.append("document_type", documentType);
      return api<EquipmentDocument>(`${base(company.id)}/${id}/documents`, { method: "POST", body: form });
    },
    onSuccess: invalidate,
  });
}

export function useUpdateDocument(id: string) {
  const { company } = useCompany();
  const invalidate = useInvalidate();
  return useMutation({
    mutationFn: ({ documentId, ...body }: { documentId: string; file_name?: string; document_type?: DocumentType }) =>
      api<EquipmentDocument>(`${base(company.id)}/${id}/documents/${documentId}`, { method: "PATCH", body }),
    onSuccess: invalidate,
  });
}

export function useDeleteDocument(id: string) {
  const { company } = useCompany();
  const invalidate = useInvalidate();
  return useMutation({
    mutationFn: (documentId: string) =>
      api<void>(`${base(company.id)}/${id}/documents/${documentId}`, { method: "DELETE" }),
    onSuccess: invalidate,
  });
}

export function downloadDocument(companyId: string, equipmentId: string, documentId: string) {
  return download(`${base(companyId)}/${equipmentId}/documents/${documentId}/content`);
}

export function useSaveGroup(kind: GroupKind) {
  const { company } = useCompany();
  const invalidate = useInvalidate();
  return useMutation({
    mutationFn: ({ id, ...body }: { id?: string; name?: string; description?: string | null }) =>
      id
        ? api<Group>(`/companies/${company.id}/${kind}/${id}`, { method: "PATCH", body })
        : api<Group>(`/companies/${company.id}/${kind}`, { method: "POST", body }),
    onSuccess: invalidate,
  });
}

export function useGroupAction(kind: GroupKind) {
  const { company } = useCompany();
  const invalidate = useInvalidate();
  return useMutation({
    mutationFn: ({ id, action }: { id: string; action: "archive" | "restore" }) =>
      api<Group>(`/companies/${company.id}/${kind}/${id}/${action}`, { method: "POST" }),
    onSuccess: invalidate,
  });
}

export function lookupByQr(companyId: string, token: string, signal?: AbortSignal) {
  return api<Equipment>(`${base(companyId)}/by-qr/${encodeURIComponent(token)}`, { signal });
}
