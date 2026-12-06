import { Link, Outlet, useLocation, useResolvedPath, useSearchParams } from "react-router";

/** Section tabs above a module's pages (equipment, inventory). The first tab ("." , the
 * module's main list) stays selected on its detail and edit pages, i.e. whenever no other
 * section is open. */
export function SectionLayout({ label, tabs }: { label: string; tabs: { to: string; label: string }[] }) {
  const { pathname } = useLocation();
  const base = useResolvedPath(".").pathname.replace(/\/$/, "");
  const inSection = (to: string) => pathname === `${base}/${to}` || pathname.startsWith(`${base}/${to}/`);
  const current = tabs.find((tab) => tab.to !== "." && inSection(tab.to))?.to ?? ".";
  return (
    <div className="mx-auto max-w-7xl space-y-5">
      <nav aria-label={label} className="-mx-1 flex gap-1 overflow-x-auto overflow-y-hidden border-b border-line px-1">
        {tabs.map((tab) => {
          const active = tab.to === current;
          return (
            <Link key={tab.to} to={tab.to} aria-current={active ? "page" : undefined}
              className={`-mb-px whitespace-nowrap border-b-2 px-3 py-2 text-sm transition ${
                active ? "border-accent font-semibold text-ink" : "border-transparent text-ink-2 hover:text-ink"}`}>
              {tab.label}
            </Link>
          );
        })}
      </nav>
      <Outlet />
    </div>
  );
}

/** List filters kept in the URL, so a filtered view can be bookmarked or shared within the
 * company. Any change other than the page offset goes back to the first page. */
export function useUrlFilters(): [URLSearchParams, (patch: Partial<Record<string, string | null>>) => void] {
  const [params, setParams] = useSearchParams();
  const update = (patch: Partial<Record<string, string | null>>) => {
    setParams((current) => {
      const next = new URLSearchParams(current);
      for (const [key, value] of Object.entries(patch)) {
        if (value) next.set(key, value);
        else next.delete(key);
      }
      if (!("offset" in patch)) next.delete("offset");
      return next;
    }, { replace: true });
  };
  return [params, update];
}
