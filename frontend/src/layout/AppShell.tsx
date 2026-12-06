import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, NavLink, Navigate, Outlet, useParams } from "react-router";

import { ApiError } from "../api/client";
import { useAuth } from "../auth/AuthProvider";
import { CompanyProvider, lastCompany, useCompany, useCompanyContextQuery } from "../company/CompanyContext";
import { Alert, Button, FullPageSpinner, ToastProvider } from "../components/ui";
import { errorMessage } from "../i18n";

/** Navigation entries; each is shown only when the role has its permission. */
export const NAV = [
  { to: "", key: "nav.dashboard", permission: "analytics.view", end: true },
  { to: "equipment", key: "nav.equipment", permission: "equipment.view" },
  { to: "requests", key: "nav.requests", permission: "maintenance_request.view" },
  { to: "work-orders", key: "nav.workOrders", permission: "work_order.view" },
  { to: "plans", key: "nav.plans", permission: "maintenance_plan.view" },
  { to: "inventory", key: "nav.inventory", permission: "spare_part.view" },
  { to: "team", key: "nav.team", permission: "user.view" },
  { to: "settings", key: "nav.settings", permission: "company.manage" },
] as const;

function Sidebar({ onNavigate }: { onNavigate?: () => void }) {
  const { t } = useTranslation();
  const { can } = useCompany();
  return (
    <nav aria-label={t("nav.main")} className="space-y-0.5">
      {NAV.filter((item) => can(item.permission)).map((item) => (
        <NavLink key={item.key} to={item.to} end={"end" in item} onClick={onNavigate}
          className={({ isActive }) =>
            `block rounded-md px-3 py-2 text-sm transition ${
              isActive ? "bg-surface-2 font-semibold text-ink" : "text-ink-2 hover:bg-surface-2 hover:text-ink"
            }`}>
          {t(item.key)}
        </NavLink>
      ))}
    </nav>
  );
}

function Shell() {
  const { t } = useTranslation();
  const { user, logout } = useAuth();
  const { company, role } = useCompany();
  const [open, setOpen] = useState(false);

  return (
    <div className="flex min-h-full">
      <aside className={`fixed inset-y-0 left-0 z-30 w-60 flex-col border-r border-line bg-surface p-3
        ${open ? "flex" : "hidden"} lg:flex`}>
        <div className="mb-4 px-3 pt-1">
          <p className="font-bold tracking-tight">{t("app.name")}</p>
          <p className="truncate text-sm text-ink-2" title={company.name}>{company.name}</p>
        </div>
        <Sidebar onNavigate={() => setOpen(false)} />
        <div className="mt-auto space-y-1 border-t border-line px-3 pt-3 text-sm">
          <p className="truncate font-medium">{user?.full_name}</p>
          <p className="text-xs text-ink-2">{role.name}</p>
          <Link to="/companies" className="block text-ink-2 hover:text-ink hover:underline">
            {t("companies.switch")}
          </Link>
          <Link to="/account" className="block text-ink-2 hover:text-ink hover:underline">{t("auth.account")}</Link>
          <button type="button" onClick={() => void logout()} className="text-ink-2 hover:text-ink hover:underline">
            {t("auth.logout")}
          </button>
        </div>
      </aside>
      {open && <div className="fixed inset-0 z-20 bg-black/30 lg:hidden" onClick={() => setOpen(false)} aria-hidden />}
      <div className="flex min-w-0 flex-1 flex-col lg:pl-60">
        <header className="flex items-center gap-3 border-b border-line bg-surface px-4 py-2 lg:hidden">
          <Button variant="ghost" aria-expanded={open} onClick={() => setOpen((v) => !v)}>☰ {t("nav.menu")}</Button>
          <span className="truncate text-sm font-medium">{company.name}</span>
        </header>
        <main className="flex-1 p-4 sm:p-6">
          <Outlet />
        </main>
      </div>
    </div>
  );
}

/** Verifies the membership (GET /companies/{id}/context) before rendering anything. */
export function CompanyLayout() {
  const { t } = useTranslation();
  const { companyId = "" } = useParams();
  const context = useCompanyContextQuery(companyId);

  if (context.isPending) return <FullPageSpinner label={t("common.loading")} />;
  if (context.error) {
    const denied = context.error instanceof ApiError && [403, 404, 422].includes(context.error.status);
    if (denied && lastCompany.get() === companyId) lastCompany.clear();
    return (
      <div className="mx-auto mt-16 max-w-md space-y-4 p-6">
        <Alert>{errorMessage(context.error)}</Alert>
        <div className="flex gap-2">
          {!denied && <Button onClick={() => void context.refetch()}>{t("common.retry")}</Button>}
          <Link to="/companies" className="rounded-md border border-line px-3.5 py-2 text-sm">{t("companies.switch")}</Link>
        </div>
      </div>
    );
  }
  return (
    <CompanyProvider context={context.data}>
      <ToastProvider>
        <Shell />
      </ToastProvider>
    </CompanyProvider>
  );
}

/** The first page a role can open (the dashboard needs analytics.view). */
export function CompanyHome({ dashboard }: { dashboard: React.ReactNode }) {
  const { can } = useCompany();
  if (can("analytics.view")) return dashboard;
  const first = NAV.find((item) => item.to && can(item.permission));
  return first ? <Navigate to={first.to} replace /> : <ComingSoon />;
}

export function ComingSoon() {
  const { t } = useTranslation();
  return (
    <div className="mx-auto mt-10 max-w-md rounded-lg border border-line bg-surface p-6 text-center">
      <h1 className="font-semibold">{t("common.soon")}</h1>
      <p className="mt-1 text-sm text-ink-2">{t("common.soonBody")}</p>
    </div>
  );
}

/** Pages that need a permission the role lacks redirect to the company home. */
export function RequirePermission({ permission, children }: { permission: string; children: React.ReactNode }) {
  const { can, company } = useCompany();
  return can(permission) ? children : <Navigate to={`/c/${company.id}`} replace />;
}
