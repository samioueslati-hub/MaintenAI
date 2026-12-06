import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import { ApiError, api } from "../api/client";
import type { Company, Language } from "../api/types";
import { useCompany } from "../company/CompanyContext";
import { Alert, Button, Card, ConfirmDialog, Field, PageHeader, SelectField, Spinner, useToast } from "../components/ui";
import { errorMessage, fmt } from "../i18n";
import { countryName, timeZones } from "./timezones";

const LANGUAGES: Language[] = ["fr", "en", "ar"];

/** The editable settings (PATCH /companies/{id}); slug and status are read-only. */
export interface CompanyUpdate {
  name?: string;
  country?: string;
  timezone?: string;
  default_language?: Language;
}

type Form = Required<CompanyUpdate>;
type Errors = Partial<Record<keyof Form, string>>;

/**
 * The company profile, under the context key: refreshing the context (after a save, by
 * another page) refreshes it too. Falls back to the context's copy (same data) for a role
 * holding company.manage without company.view.
 */
function useCompanyProfile(companyId: string, fallback: Company) {
  return useQuery({
    queryKey: ["company-context", companyId, "profile"],
    queryFn: async ({ signal }) => {
      try {
        return await api<Company>(`/companies/${companyId}`, { signal });
      } catch (err) {
        if (err instanceof ApiError && err.status === 403) return fallback;
        throw err;
      }
    },
  });
}

function changes(form: Form, company: Company): CompanyUpdate {
  const body: CompanyUpdate = {};
  if (form.name.trim() !== company.name) body.name = form.name.trim();
  if (form.country !== company.country) body.country = form.country;
  if (form.timezone !== company.timezone) body.timezone = form.timezone;
  if (form.default_language !== company.default_language) body.default_language = form.default_language;
  return body;
}

function SettingsForm({ company }: { company: Company }) {
  const { t } = useTranslation();
  const { can } = useCompany();
  const toast = useToast();
  const queryClient = useQueryClient();
  const [form, setForm] = useState<Form>({
    name: company.name, country: company.country, timezone: company.timezone, default_language: company.default_language,
  });
  const [errors, setErrors] = useState<Errors>({});
  const [confirming, setConfirming] = useState<CompanyUpdate | null>(null);
  const [failure, setFailure] = useState<string | null>(null);
  const zones = useMemo(() => timeZones(company.timezone), [company.timezone]);
  const country = countryName(form.country);

  const save = useMutation({
    mutationFn: (body: CompanyUpdate) => api<Company>(`/companies/${company.id}`, { method: "PATCH", body }),
    onSuccess: async () => {
      // Name, time zone and language are read from the context everywhere; the picker lists companies.
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["company-context", company.id] }),
        queryClient.invalidateQueries({ queryKey: ["my-companies"] }),
        queryClient.invalidateQueries({ queryKey: ["dashboard", company.id] }),
      ]);
    },
  });

  const set = <K extends keyof Form>(key: K) => (value: Form[K]) => {
    setForm((f) => ({ ...f, [key]: value }));
    setErrors((e) => ({ ...e, [key]: undefined }));
  };

  function validate(): Errors {
    const found: Errors = {};
    const name = form.name.trim();
    if (!name) found.name = t("settings.required");
    else if (name.length > 200) found.name = t("settings.nameTooLong");
    if (!/^[A-Z]{2}$/.test(form.country)) found.country = t("settings.invalidCountry");
    if (!form.timezone) found.timezone = t("settings.required");
    if (!LANGUAGES.includes(form.default_language)) found.default_language = t("settings.required");
    return found;
  }

  async function send(body: CompanyUpdate) {
    try {
      await save.mutateAsync(body);
      setConfirming(null);
      toast(t("settings.saved"));
    } catch (err) {
      setConfirming(null);
      // Shown on the field when the API says which one; otherwise above the form.
      const found: Errors = {};
      if (err instanceof ApiError) {
        if (err.code === "invalid_value" && body.timezone) found.timezone = t("settings.invalidTimezone");
        for (const item of err.errors ?? []) {
          const field = item.loc?.[item.loc.length - 1];
          if (field === "name" || field === "country" || field === "timezone" || field === "default_language") {
            found[field] = t(`settings.invalid.${field}`);
          }
        }
      }
      if (Object.keys(found).length) setErrors(found);
      else setFailure(errorMessage(err));
    }
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    if (save.isPending) return;
    setFailure(null);
    const found = validate();
    setErrors(found);
    if (Object.keys(found).length) return;
    const body = changes(form, company);
    if (Object.keys(body).length === 0) {
      toast(t("settings.unchanged"));
      return;
    }
    // A new time zone changes how dates are read: confirm first.
    if (body.timezone) setConfirming(body);
    else void send(body);
  }

  return (
    <form onSubmit={submit} noValidate className="space-y-4">
      {failure && <Alert>{failure}</Alert>}
      <Card title={t("settings.profile")}>
        <div className="grid gap-4 sm:grid-cols-2">
          <div className="sm:col-span-2">
            <Field label={t("settings.name")} required maxLength={200} value={form.name} error={errors.name}
              onChange={(e) => set("name")(e.target.value)} />
          </div>
          <Field label={t("settings.country")} required maxLength={2} value={form.country} error={errors.country}
            className="uppercase" autoComplete="country"
            hint={country ?? t("settings.countryHint")}
            onChange={(e) => set("country")(e.target.value.toUpperCase().replace(/[^A-Z]/g, ""))} />
          <SelectField label={t("settings.language")} value={form.default_language} error={errors.default_language}
            hint={t("settings.languageHint")}
            onChange={(e) => set("default_language")(e.target.value as Language)}>
            {LANGUAGES.map((l) => <option key={l} value={l}>{t(`settings.languages.${l}`)}</option>)}
          </SelectField>
          <div className="sm:col-span-2">
            <SelectField label={t("settings.timezone")} required value={form.timezone} error={errors.timezone}
              hint={t("settings.timezoneHint")} onChange={(e) => set("timezone")(e.target.value)}>
              {zones.map((z) => <option key={z} value={z}>{z}</option>)}
            </SelectField>
          </div>
        </div>
      </Card>
      <Card title={t("settings.identity")}>
        <dl className="grid gap-4 sm:grid-cols-3">
          <div>
            <dt className="text-xs text-ink-2">{t("settings.slug")}</dt>
            <dd className="font-mono text-sm">{company.slug}</dd>
          </div>
          <div>
            <dt className="text-xs text-ink-2">{t("settings.status")}</dt>
            <dd className="text-sm">{t(`settings.statuses.${company.status}`)}</dd>
          </div>
          <div>
            <dt className="text-xs text-ink-2">{t("settings.createdAt")}</dt>
            <dd className="text-sm">{fmt.day(company.created_at, company.timezone)}</dd>
          </div>
        </dl>
        <p className="mt-3 text-xs text-ink-2">{t("settings.readOnlyHint")}</p>
      </Card>
      {can("department.manage") && can("equipment.view") && (
        <Card title={t("settings.administration")}>
          <p className="mb-2 text-sm text-ink-2">{t("settings.administrationHint")}</p>
          <div className="flex flex-wrap gap-2">
            <Link to="../equipment/departments" relative="path"
              className="rounded-md border border-line px-3.5 py-2 text-sm font-medium hover:bg-surface-2">
              {t("equipment.tabs.departments")}
            </Link>
            <Link to="../equipment/categories" relative="path"
              className="rounded-md border border-line px-3.5 py-2 text-sm font-medium hover:bg-surface-2">
              {t("equipment.tabs.categories")}
            </Link>
          </div>
        </Card>
      )}
      <div className="flex justify-end">
        <Button type="submit" disabled={save.isPending}>{save.isPending ? t("common.saving") : t("common.save")}</Button>
      </div>
      <ConfirmDialog open={!!confirming} title={t("settings.timezoneConfirmTitle")}
        body={confirming && (
          <div className="space-y-2">
            <p>{t("settings.timezoneConfirmBody", { from: company.timezone, to: confirming.timezone })}</p>
            <ul className="list-disc space-y-0.5 pl-5">
              <li>{t("settings.timezoneEffects.dueDates")}</li>
              <li>{t("settings.timezoneEffects.plans")}</li>
              <li>{t("settings.timezoneEffects.dashboard")}</li>
            </ul>
          </div>
        )}
        confirmLabel={t("settings.timezoneConfirm")} busy={save.isPending}
        onClose={() => setConfirming(null)} onConfirm={() => confirming && void send(confirming)} />
    </form>
  );
}

export function CompanySettingsPage() {
  const { t } = useTranslation();
  const { company } = useCompany();
  const profile = useCompanyProfile(company.id, company);
  const data = profile.data;
  return (
    <div className="mx-auto max-w-3xl space-y-4">
      <PageHeader title={t("settings.title")} subtitle={t("settings.subtitle")} />
      {profile.isPending && <Spinner label={t("common.loading")} />}
      {profile.error && <Alert>{errorMessage(profile.error)}</Alert>}
      {data && (
        // Remounted when the saved values come back, so the form shows them.
        <SettingsForm key={`${data.name}|${data.country}|${data.timezone}|${data.default_language}`} company={data} />
      )}
    </div>
  );
}
