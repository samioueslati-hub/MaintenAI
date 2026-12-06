import { lazy, Suspense, type ComponentType, type ReactElement } from "react";
import { useTranslation } from "react-i18next";
import { Link, Navigate, Outlet, createBrowserRouter, useLocation } from "react-router";

import { useAuth } from "./auth/AuthProvider";
import { lastCompany } from "./company/CompanyContext";
import { FullPageSpinner } from "./components/ui";
import { CompanyHome, CompanyLayout, ComingSoon, NAV, RequirePermission } from "./layout/AppShell";
import { EquipmentLayout } from "./equipment/EquipmentLayout";
import { InventoryLayout } from "./inventory/InventoryLayout";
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

/** A page loaded on first use, with the standard loading state meanwhile. */
function lazyPage<P extends object = object>(load: () => Promise<ComponentType<P>>) {
  const Page = lazy(() => load().then((component) => ({ default: component })));
  return function LazyPage(props: P) {
    const { t } = useTranslation();
    return (
      <Suspense fallback={<FullPageSpinner label={t("common.loading")} />}>
        <Page {...props} />
      </Suspense>
    );
  };
}

const equipment = () => import("./equipment/pages");
const EquipmentListPage = lazyPage(() => equipment().then((m) => m.EquipmentListPage));
const EquipmentCreatePage = lazyPage(() => equipment().then((m) => m.EquipmentCreatePage));
const EquipmentEditPage = lazyPage(() => equipment().then((m) => m.EquipmentEditPage));
const EquipmentDetailPage = lazyPage(() => equipment().then((m) => m.EquipmentDetailPage));
const GroupsPage = lazyPage(() => equipment().then((m) => m.GroupsPage));
const ScanPage = lazyPage(() => equipment().then((m) => m.ScanPage));
const ScanLinkPage = lazyPage(() => equipment().then((m) => m.ScanLinkPage));

const inventory = () => import("./inventory/pages");
const PartsListPage = lazyPage(() => inventory().then((m) => m.PartsListPage));
const PartCreatePage = lazyPage(() => inventory().then((m) => m.PartCreatePage));
const PartEditPage = lazyPage(() => inventory().then((m) => m.PartEditPage));
const PartDetailPage = lazyPage(() => inventory().then((m) => m.PartDetailPage));
const ValuationPage = lazyPage(() => inventory().then((m) => m.ValuationPage));

const maintenance = () => import("./maintenance/pages");
const RequestsListPage = lazyPage(() => maintenance().then((m) => m.RequestsListPage));
const RequestCreatePage = lazyPage(() => maintenance().then((m) => m.RequestCreatePage));
const RequestEditPage = lazyPage(() => maintenance().then((m) => m.RequestEditPage));
const RequestDetailPage = lazyPage(() => maintenance().then((m) => m.RequestDetailPage));
const WorkOrdersListPage = lazyPage(() => maintenance().then((m) => m.WorkOrdersListPage));
const WorkOrderCreatePage = lazyPage(() => maintenance().then((m) => m.WorkOrderCreatePage));
const WorkOrderEditPage = lazyPage(() => maintenance().then((m) => m.WorkOrderEditPage));
const WorkOrderDetailPage = lazyPage(() => maintenance().then((m) => m.WorkOrderDetailPage));
const PlansListPage = lazyPage(() => maintenance().then((m) => m.PlansListPage));
const PlanCreatePage = lazyPage(() => maintenance().then((m) => m.PlanCreatePage));
const PlanEditPage = lazyPage(() => maintenance().then((m) => m.PlanEditPage));
const PlanDetailPage = lazyPage(() => maintenance().then((m) => m.PlanDetailPage));

const CompanySettingsPage = lazyPage(() => import("./settings/CompanySettingsPage").then((m) => m.CompanySettingsPage));
const AccountPage = lazyPage(() => import("./account/AccountPage").then((m) => m.AccountPage));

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

const BUILT: string[] = ["equipment", "inventory", "requests", "work-orders", "plans", "settings"];

/** A section guarded by `permission`, with routes for its list, creation, detail and edit pages. */
function section(path: string, permission: string, pages: {
  list: ReactElement; create: ReactElement; createPermission: string;
  detail: ReactElement; edit: ReactElement; editPermission?: string; param: string;
}) {
  return {
    path,
    element: <RequirePermission permission={permission}><Outlet /></RequirePermission>,
    children: [
      { index: true, element: pages.list },
      { path: "new", element: <RequirePermission permission={pages.createPermission}>{pages.create}</RequirePermission> },
      { path: `:${pages.param}`, element: pages.detail },
      {
        // Edit rights depend on the record (requester, assignee, status): the page itself decides.
        path: `:${pages.param}/edit`,
        element: pages.editPermission
          ? <RequirePermission permission={pages.editPermission}>{pages.edit}</RequirePermission> : pages.edit,
      },
    ],
  };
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
      { path: "/account", element: <AccountPage /> },
      {
        path: "/c/:companyId",
        element: <CompanyLayout />,
        children: [
          { index: true, element: <CompanyHome dashboard={<LazyDashboard />} /> },
          {
            path: "equipment",
            element: <RequirePermission permission="equipment.view"><EquipmentLayout /></RequirePermission>,
            children: [
              { index: true, element: <EquipmentListPage /> },
              {
                path: "new",
                element: <RequirePermission permission="equipment.manage"><EquipmentCreatePage /></RequirePermission>,
              },
              { path: "departments", element: <GroupsPage type="departments" /> },
              { path: "categories", element: <GroupsPage type="categories" /> },
              { path: "scan", element: <ScanPage /> },
              { path: ":equipmentId", element: <EquipmentDetailPage /> },
              {
                path: ":equipmentId/edit",
                element: <RequirePermission permission="equipment.manage"><EquipmentEditPage /></RequirePermission>,
              },
            ],
          },
          {
            path: "inventory",
            element: <RequirePermission permission="spare_part.view"><InventoryLayout /></RequirePermission>,
            children: [
              { index: true, element: <PartsListPage /> },
              {
                path: "new",
                element: <RequirePermission permission="spare_part.manage"><PartCreatePage /></RequirePermission>,
              },
              { path: "valuation", element: <ValuationPage /> },
              { path: ":partId", element: <PartDetailPage /> },
              {
                path: ":partId/edit",
                element: <RequirePermission permission="spare_part.manage"><PartEditPage /></RequirePermission>,
              },
            ],
          },
          section("requests", "maintenance_request.view", {
            list: <RequestsListPage />, create: <RequestCreatePage />, createPermission: "maintenance_request.create",
            detail: <RequestDetailPage />, edit: <RequestEditPage />, param: "requestId",
          }),
          section("work-orders", "work_order.view", {
            list: <WorkOrdersListPage />, create: <WorkOrderCreatePage />, createPermission: "work_order.create",
            detail: <WorkOrderDetailPage />, edit: <WorkOrderEditPage />, editPermission: "work_order.manage",
            param: "workOrderId",
          }),
          section("plans", "maintenance_plan.view", {
            list: <PlansListPage />, create: <PlanCreatePage />, createPermission: "maintenance_plan.manage",
            detail: <PlanDetailPage />, edit: <PlanEditPage />, editPermission: "maintenance_plan.manage", param: "planId",
          }),
          {
            path: "settings",
            element: <RequirePermission permission="company.manage"><CompanySettingsPage /></RequirePermission>,
          },
          ...NAV.filter((item) => item.to && !BUILT.includes(item.to)).map((item) => ({
            path: item.to,
            element: <RequirePermission permission={item.permission}><ComingSoon /></RequirePermission>,
          })),
        ],
      },
      {
        // Deep link encoded in printed QR labels (MAINTENAI_FRONTEND_URL/scan/<company>/<token>).
        path: "/scan/:companyId/:token",
        element: <CompanyLayout />,
        children: [
          { index: true, element: <RequirePermission permission="equipment.view"><ScanLinkPage /></RequirePermission> },
        ],
      },
    ],
  },
  { path: "*", element: <NotFound /> },
];

export const createRouter = () => createBrowserRouter(routes);
