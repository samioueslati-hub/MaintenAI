import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { Link, useNavigate } from "react-router";

import { api } from "../api/client";
import type { Company, Membership } from "../api/types";
import { useAuth } from "../auth/AuthProvider";
import { lastCompany } from "../company/CompanyContext";
import { Alert, Button, Card, Field, Spinner } from "../components/ui";
import { errorMessage } from "../i18n";

function slugify(name: string): string {
  return name
    .normalize("NFD")
    .replace(/[̀-ͯ]/g, "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 63);
}

export function useMyCompanies() {
  return useQuery({ queryKey: ["my-companies"], queryFn: () => api<Membership[]>("/me/companies") });
}

function CreateCompany() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [name, setName] = useState("");
  const [slug, setSlug] = useState("");
  const [slugEdited, setSlugEdited] = useState(false);
  const create = useMutation({
    mutationFn: () => api<Company>("/companies", { method: "POST", body: { name: name.trim(), slug } }),
    onSuccess: async (company) => {
      await queryClient.invalidateQueries({ queryKey: ["my-companies"] });
      lastCompany.set(company.id);
      navigate(`/c/${company.id}`);
    },
  });

  function submit(event: FormEvent) {
    event.preventDefault();
    create.mutate();
  }

  return (
    <Card title={t("companies.createTitle")}>
      <form onSubmit={submit} className="space-y-4" noValidate>
        <p className="text-sm text-ink-2">{t("companies.createHint")}</p>
        {create.error && <Alert>{errorMessage(create.error)}</Alert>}
        <Field label={t("companies.name")} required maxLength={200} value={name}
          onChange={(e) => {
            setName(e.target.value);
            if (!slugEdited) setSlug(slugify(e.target.value));
          }} />
        <Field label={t("companies.slug")} hint={t("companies.slugHint")} required pattern="[a-z0-9]+(-[a-z0-9]+)*"
          maxLength={63} value={slug}
          onChange={(e) => {
            setSlugEdited(true);
            setSlug(e.target.value.toLowerCase());
          }} />
        <Button type="submit" disabled={create.isPending || !name.trim() || !/^[a-z0-9]+(-[a-z0-9]+)*$/.test(slug)
          || slug.length < 2}>
          {create.isPending ? t("companies.creating") : t("companies.create")}
        </Button>
      </form>
    </Card>
  );
}

export function CompaniesPage() {
  const { t } = useTranslation();
  const { user, logout } = useAuth();
  const companies = useMyCompanies();

  return (
    <main className="mx-auto max-w-2xl space-y-6 p-6">
      <header className="flex items-center justify-between">
        <div>
          <h1 className="text-xl font-semibold">{t("companies.title")}</h1>
          <p className="text-sm text-ink-2">{t("companies.subtitle")}</p>
        </div>
        <div className="text-right text-sm">
          <p className="font-medium">{user?.full_name}</p>
          <Link to="/account" className="mr-3 text-ink-2 hover:text-ink hover:underline">{t("auth.account")}</Link>
          <button type="button" className="text-ink-2 hover:text-ink hover:underline" onClick={() => void logout()}>
            {t("auth.logout")}
          </button>
        </div>
      </header>

      {companies.isPending && <Spinner label={t("common.loading")} />}
      {companies.error && <Alert>{errorMessage(companies.error)}</Alert>}
      {companies.data && companies.data.length === 0 && <p className="text-sm text-ink-2">{t("companies.empty")}</p>}
      {companies.data && companies.data.length > 0 && (
        <ul className="divide-y divide-line overflow-hidden rounded-lg border border-line bg-surface">
          {companies.data.map(({ company, status, membership_id }) => {
            const usable = status === "active" && company.status === "active";
            return (
              <li key={membership_id} className="flex items-center justify-between gap-3 px-4 py-3">
                <div>
                  <p className="font-medium">{company.name}</p>
                  <p className="text-xs text-ink-2">
                    {company.slug} · {company.timezone}
                    {status === "disabled" && ` · ${t("companies.disabled")}`}
                    {company.status === "suspended" && ` · ${t("companies.suspended")}`}
                  </p>
                </div>
                {usable && (
                  <Link to={`/c/${company.id}`} onClick={() => lastCompany.set(company.id)}
                    className="rounded-md border border-line px-3 py-1.5 text-sm font-medium hover:bg-surface-2">
                    {t("companies.open")}
                  </Link>
                )}
              </li>
            );
          })}
        </ul>
      )}
      <CreateCompany />
    </main>
  );
}
