import { lazy, Suspense } from "react";
import { useTranslation } from "react-i18next";
import { Link, Navigate, Outlet, createBrowserRouter, useLocation } from "react-router";

import { useAuth } from "./auth/AuthProvider";
import { lastCompany } from "./company/CompanyContext";
import { FullPageSpinner } from "./components/ui";
import { CompanyHome, CompanyLayout, ComingSoon, NAV, RequirePermission } from "./layout/AppShell";
import { LoginPage, RegisterPage } from "./pages/AuthPages";
import { CompaniesPage } from "./pages/CompaniesPage";

// Charts are the heaviest dependency: load them with the dashboard only.
const DashboardPage = lazy(() => import("./dashboard/DashboardPage").then((m) => ({ default: m.DashboardPage })));

function LazyDashboard() {
  const { t } = useTranslation();
  return (
    <Suspense fallback={<FullPageSpinner label={t("common.loading")} />}>
      <DashboardPage />
    </Suspense>
  );
}

function RequireAuth() {
  const { t } = useTranslation();
  const { status } = useAuth();
  const location = useLocation();
  if (status === "restoring") return <FullPageSpinner label={t("common.loading")} />;
  if (status === "signed-out") return <Navigate to="/login" replace state={{ from: location.pathname }} />;
  return <Outlet />;
}

function PublicOnly() {
  const { t } = useTranslation();
  const { status } = useAuth();
  if (status === "restoring") return <FullPageSpinner label={t("common.loading")} />;
  if (status === "signed-in") return <Navigate to="/" replace />;
  return <Outlet />;
}

function Home() {
  const last = lastCompany.get();
  return <Navigate to={last ? `/c/${last}` : "/companies"} replace />;
}

function NotFound() {
  const { t } = useTranslation();
  return (
    <main className="mx-auto mt-16 max-w-md p-6 text-center">
      <h1 className="text-lg font-semibold">{t("notFound.title")}</h1>
      <Link to="/" className="mt-2 inline-block text-sm text-accent hover:underline">{t("notFound.back")}</Link>
    </main>
  );
}

export const routes = [
  {
    element: <PublicOnly />,
    children: [
      { path: "/login", element: <LoginPage /> },
      { path: "/register", element: <RegisterPage /> },
    ],
  },
  {
    element: <RequireAuth />,
    children: [
      { path: "/", element: <Home /> },
      { path: "/companies", element: <CompaniesPage /> },
      {
        path: "/c/:companyId",
        element: <CompanyLayout />,
        children: [
          { index: true, element: <CompanyHome dashboard={<LazyDashboard />} /> },
          ...NAV.filter((item) => item.to).map((item) => ({
            path: item.to,
            element: <RequirePermission permission={item.permission}><ComingSoon /></RequirePermission>,
          })),
        ],
      },
    ],
  },
  { path: "*", element: <NotFound /> },
];

export const createRouter = () => createBrowserRouter(routes);
