import { useQuery } from "@tanstack/react-query";
import { NavLink, Navigate, Outlet, useLocation } from "react-router-dom";
import { api } from "../api/client";
import { isManager, useAuth, type Role } from "../auth/AuthContext";
import { roleLabel } from "./format";
import { PageErrorBoundary } from "./guards";
import { ThemeSwitch } from "./theme";

interface NavItem {
  to: string;
  label: string;
  roles?: Role[];
}

// Navigation only hides what a role can't use; the server enforces every rule regardless.
const NAV: NavItem[] = [
  { to: "/", label: "Dashboard" },
  { to: "/quotations", label: "Quotations" },
  { to: "/customers", label: "Customers" },
  { to: "/leads", label: "Leads" },
  { to: "/follow-ups", label: "Follow-ups" },
  { to: "/test-rides", label: "Test rides" },
  { to: "/vehicles", label: "Vehicles" },
  { to: "/reports", label: "Reports" },
  { to: "/team", label: "Team", roles: ["OWNER", "HEAD_OF_SALES"] },
  { to: "/settings", label: "Settings", roles: ["OWNER", "HEAD_OF_SALES"] },
];

interface Inbox {
  items: unknown[];
  unread: number;
}

export function Layout() {
  const { session, signOut } = useAuth();
  const { pathname } = useLocation();
  const tenant = session?.active_tenant;
  const ready = tenant?.status === "ACTIVE";
  const inbox = useQuery({
    queryKey: ["notifications", "count"],
    queryFn: () => api<Inbox>("/api/v1/notifications?limit=1"),
    enabled: ready,
    refetchInterval: 60_000,
  });

  if (!session) return <Navigate to="/login" replace />;
  if (!tenant) return <Navigate to="/select-showroom" replace />;

  return (
    <div className="shell">
      <aside className="sidebar">
        <div className="brand">QuickQuotation</div>
        <div className="showroom">
          <strong>{tenant.name}</strong>
          <span className="muted">{roleLabel(tenant.role)}</span>
        </div>
        <nav>
          {NAV.filter((n) => !n.roles || n.roles.includes(tenant.role)).map((n) => (
            <NavLink key={n.to} to={n.to} end={n.to === "/"}>
              {n.label}
            </NavLink>
          ))}
        </nav>
        <div className="sidebar-foot">
          <NavLink to="/notifications" className="inbox-link">
            Notifications{inbox.data && inbox.data.unread > 0 && <span className="badge">{inbox.data.unread}</span>}
          </NavLink>
          {session.tenants.length > 1 && <NavLink to="/select-showroom">Switch showroom</NavLink>}
          <ThemeSwitch compact />
          <span className="muted small">{session.user.email}</span>
          <button className="link" onClick={signOut}>Sign out</button>
        </div>
      </aside>
      <main className="content">
        {!ready ? (
          <div className="card notice">
            <h2>{tenant.status === "SUSPENDED" ? `${tenant.name} is suspended` : `${tenant.name} isn't open yet`}</h2>
            <p className="muted">
              {tenant.status === "SUSPENDED"
                ? "This showroom is suspended. Contact QuickQuotation support."
                : "Its database is being set up or the Owner hasn't joined yet. This page will work once it's ready."}
            </p>
          </div>
        ) : (
          <PageErrorBoundary resetKey={pathname}><Outlet /></PageErrorBoundary>
        )}
      </main>
    </div>
  );
}

export function useIsManager() {
  return isManager(useAuth().session?.active_tenant?.role ?? null);
}
