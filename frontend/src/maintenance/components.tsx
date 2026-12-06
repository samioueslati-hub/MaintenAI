import { useEffect, useId, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";

import type { EquipmentRef, PersonRef, StatusChange } from "../api/types";
import { useCompany } from "../company/CompanyContext";
import { Button, Card } from "../components/ui";
import { errorMessage, fmt } from "../i18n";
import { useAssignableMembers, useEquipmentById, useEquipmentSearch } from "./api";

export const personName = (person: PersonRef | null | undefined, fallback: string) => person?.full_name ?? fallback;

/** Debounces a typed value (one request per pause, not per keystroke). */
export function useDebounced(value: string, delay = 300): string {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setDebounced(value.trim()), delay);
    return () => clearTimeout(timer);
  }, [value, delay]);
  return debounced;
}

/** Search-then-select of an active equipment item. The API re-checks that it is active and in the company. */
export function EquipmentPicker({ value, initial, onChange, error, required, disabled }: {
  value: string;
  initial?: EquipmentRef | null;
  onChange: (id: string) => void;
  error?: string | null;
  required?: boolean;
  disabled?: boolean;
}) {
  const { t } = useTranslation();
  const id = useId();
  const [search, setSearch] = useState("");
  const debounced = useDebounced(search);
  const results = useEquipmentSearch(debounced);
  const options = results.data?.items ?? [];
  // A value chosen elsewhere (`?equipment_id=` links) may not be among the search results: load it, so
  // the selection is always visible. Missing, archived or inaccessible equipment clears it instead.
  const outside = !!value && value !== initial?.id && !!results.data && !options.some((e) => e.id === value);
  const selected = useEquipmentById(value, outside);
  const invalid = outside && (!!selected.error || !!selected.data?.archived_at);
  useEffect(() => {
    if (invalid) onChange("");
  }, [invalid]); // eslint-disable-line react-hooks/exhaustive-deps
  const known = initial ?? (outside && selected.data && !selected.data.archived_at
    ? { id: selected.data.id, asset_code: selected.data.asset_code, name: selected.data.name } : null);
  const showInitial = known && !options.some((e) => e.id === known.id);
  return (
    <div className="space-y-1.5">
      <label htmlFor={`${id}-search`} className="block text-sm font-medium">
        {t("maintenance.fields.equipment")}{required && <span className="text-critical" aria-hidden> *</span>}
      </label>
      <div className="grid gap-2 sm:grid-cols-[1fr_1.4fr]">
        <input id={`${id}-search`} type="search" value={search} maxLength={100} disabled={disabled}
          placeholder={t("maintenance.equipmentSearch")} aria-label={t("maintenance.equipmentSearch")}
          onChange={(e) => setSearch(e.target.value)}
          className="block w-full rounded-md border border-line bg-surface px-3 py-2 text-sm placeholder:text-ink-2
            focus:border-accent focus:outline-2 focus:outline-accent/30 disabled:opacity-60" />
        <select id={id} value={value} disabled={disabled} required={required}
          aria-label={t("maintenance.fields.equipment")} aria-invalid={error ? true : undefined}
          aria-describedby={error ? `${id}-error` : undefined} onChange={(e) => onChange(e.target.value)}
          className="block w-full rounded-md border border-line bg-surface px-3 py-2 text-sm text-ink
            focus:border-accent focus:outline-2 focus:outline-accent/30 aria-[invalid=true]:border-critical disabled:opacity-60">
          <option value="">{results.isFetching ? t("common.loading") : t("maintenance.chooseEquipment")}</option>
          {showInitial && <option value={known.id}>{known.asset_code} — {known.name}</option>}
          {options.map((e) => <option key={e.id} value={e.id}>{e.asset_code} — {e.name}</option>)}
        </select>
      </div>
      {results.error && <p className="text-xs text-critical">{errorMessage(results.error)}</p>}
      {results.data && options.length === 0 && debounced && (
        <p className="text-xs text-ink-2">{t("maintenance.noEquipmentMatch")}</p>
      )}
      {error && <p id={`${id}-error`} className="text-xs text-critical">{error}</p>}
    </div>
  );
}

/**
 * Technicians who may be assigned. Listing members needs `user.view`; without it the picker
 * explains that assignment happens later. The API validates every id (`invalid_assignee`).
 */
export function AssigneePicker({ value, onChange, single = false, legend, exclude }: {
  value: string[];
  onChange: (ids: string[]) => void;
  single?: boolean;
  legend?: string;
  /** Members not to offer (e.g. already assigned). */
  exclude?: string[];
}) {
  const { t } = useTranslation();
  const { can } = useCompany();
  const query = useAssignableMembers(can("user.view"));
  const members = { ...query, data: query.data?.filter((m) => !exclude?.includes(m.membership_id)) };
  const title = legend ?? t("maintenance.fields.assignees");
  if (!can("user.view")) return <p className="text-sm text-ink-2">{t("maintenance.assigneesUnavailable")}</p>;
  return (
    <fieldset className="space-y-1.5">
      <legend className="text-sm font-medium">{title}</legend>
      {members.isPending && <p className="text-sm text-ink-2">{t("common.loading")}</p>}
      {members.error && <p className="text-sm text-critical">{t("maintenance.assigneesError")}</p>}
      {members.data?.length === 0 && (
        <p className="text-sm text-ink-2">{t(query.data?.length ? "maintenance.allAssigned" : "maintenance.noTechnicians")}</p>
      )}
      {members.data && members.data.length > 0 && (
        single ? (
          <select value={value[0] ?? ""} aria-label={title} onChange={(e) => onChange(e.target.value ? [e.target.value] : [])}
            className="block w-full rounded-md border border-line bg-surface px-3 py-2 text-sm text-ink
              focus:border-accent focus:outline-2 focus:outline-accent/30">
            <option value="">{t("maintenance.nobody")}</option>
            {members.data.map((m) => <option key={m.membership_id} value={m.membership_id}>{m.full_name} · {m.role.name}</option>)}
          </select>
        ) : (
          <div className="grid gap-1 sm:grid-cols-2">
            {members.data.map((m) => (
              <label key={m.membership_id} className="inline-flex items-center gap-2 text-sm">
                <input type="checkbox" className="size-4 accent-[var(--accent)]" checked={value.includes(m.membership_id)}
                  onChange={(e) => onChange(e.target.checked ? [...value, m.membership_id]
                    : value.filter((v) => v !== m.membership_id))} />
                <span>{m.full_name} <span className="text-xs text-ink-2">· {m.role.name}</span></span>
              </label>
            ))}
          </div>
        )
      )}
    </fieldset>
  );
}

/** An editable list of checklist lines (creation forms, request conversion, plan checklist). */
export function ChecklistEditor({ value, onChange, label, max = 100 }: {
  value: string[];
  onChange: (items: string[]) => void;
  label: string;
  max?: number;
}) {
  const { t } = useTranslation();
  const [draft, setDraft] = useState("");
  const id = useId();
  const add = () => {
    const text = draft.trim();
    if (!text || value.length >= max) return;
    onChange([...value, text]);
    setDraft("");
  };
  return (
    <div className="space-y-2">
      <label htmlFor={id} className="block text-sm font-medium">{label}</label>
      {value.length > 0 && (
        <ol className="space-y-1">
          {value.map((item, index) => (
            <li key={`${index}-${item}`} className="flex items-start justify-between gap-2 rounded-md bg-surface-2 px-3 py-1.5 text-sm">
              <span><span className="tabular text-ink-2">{index + 1}.</span> {item}</span>
              <button type="button" className="text-xs text-ink-2 hover:text-critical hover:underline"
                aria-label={t("maintenance.checklist.removeItem", { item })}
                onClick={() => onChange(value.filter((_, i) => i !== index))}>
                {t("common.delete")}
              </button>
            </li>
          ))}
        </ol>
      )}
      <div className="flex gap-2">
        <input id={id} value={draft} maxLength={2000} placeholder={t("maintenance.checklist.placeholder")}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); add(); } }}
          className="block w-full rounded-md border border-line bg-surface px-3 py-2 text-sm placeholder:text-ink-2
            focus:border-accent focus:outline-2 focus:outline-accent/30" />
        <Button variant="secondary" onClick={add} disabled={!draft.trim() || value.length >= max}>{t("common.add")}</Button>
      </div>
    </div>
  );
}

/** Status history, newest first, in the company's time zone. */
export function Timeline({ entries, label }: { entries: StatusChange[]; label: (status: string) => string }) {
  const { t } = useTranslation();
  const tz = useCompany().company.timezone;
  const ordered = [...entries].sort((a, b) => b.changed_at.localeCompare(a.changed_at));
  return (
    <Card title={t("maintenance.history")}>
      {ordered.length === 0 ? <p className="text-sm text-ink-2">—</p> : (
        <ol className="space-y-3">
          {ordered.map((entry, index) => (
            <li key={`${entry.changed_at}-${index}`} className="border-l-2 border-line pl-3 text-sm">
              <p className="font-medium">
                {entry.from_status ? `${label(entry.from_status)} → ` : ""}{label(entry.to_status)}
              </p>
              <p className="text-xs text-ink-2">
                {fmt.dateTime(entry.changed_at, tz)} · {personName(entry.changed_by, t("maintenance.system"))}
              </p>
              {entry.note && <p className="mt-0.5 whitespace-pre-line text-ink-2">{entry.note}</p>}
            </li>
          ))}
        </ol>
      )}
    </Card>
  );
}

export function Detail({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div>
      <dt className="text-xs text-ink-2">{label}</dt>
      <dd className="text-sm">{children}</dd>
    </div>
  );
}

/** Money typed with a comma or a dot; null when invalid. Same rule as the inventory forms. */
export { parseMoney, moneyInput } from "../inventory/values";
