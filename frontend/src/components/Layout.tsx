import { useQuery } from "@tanstack/react-query";
import { Link, NavLink, Navigate, Outlet, useLocation } from "react-router-dom";
import { api } from "../api/client";
import { isManager, useAuth, type Role } from "../auth/AuthContext";
import { roleLabel } from "./format";
import { MenuButton, useMobileMenu } from "./mobileMenu";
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
  { to: "/insights", label: "Insights" },
  { to: "/team", label: "Team", roles: ["OWNER", "HEAD_OF_SALES"] },
  { to: "/settings", label: "Settings", roles: ["OWNER", "HEAD_OF_SALES"] },
  { to: "/credits", label: "Message credits", roles: ["OWNER", "HEAD_OF_SALES"] },
  { to: "/plans", label: "Plans", roles: ["OWNER"] },
];

interface Trial {
  billing: { trial_ends_at: string | null; trial_days_left: number | null; read_only: boolean } | null;
}

/** Owners see how long the free trial has left, and that it has ended. */
function TrialNotice() {
  const s = useQuery({ queryKey: ["subscription"], queryFn: () => api<Trial>("/api/v1/showroom/subscription"),
    refetchInterval: 15 * 60_000 });
  const b = s.data?.billing;
  if (!b?.trial_ends_at) return null;
  const left = b.trial_days_left ?? 0;
  return (
    <div className={`card notice trial${b.read_only || left <= 3 ? " warn" : " success"}`} role="status">
      <span>
        {b.read_only
          ? "Your free trial has ended. You can still view and export everything; choose a plan to carry on."
          : `Free trial: ${left === 0 ? "ends today" : `${left} day${left === 1 ? "" : "s"} left`}. You're trying the Advanced plan's features.`}
      </span>
      {" "}<Link to="/plans">See plans</Link>
    </div>
  );
}

interface Inbox {
  items: unknown[];
  unread: number;
}

export function Layout() {
  const { session, signOut } = useAuth();
  const { pathname } = useLocation();
  const tenant = session?.active_tenant;
  const ready = tenant?.status === "ACTIVE";
  const menu = useMobileMenu();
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
      <aside className={menu.className} id="side-menu">
        <div className="mobile-bar">
          <strong>{tenant.name}</strong>
          <NavLink to="/notifications" className="inbox-link" aria-label="Notifications">
            🔔{inbox.data && inbox.data.unread > 0 && <span className="badge">{inbox.data.unread}</span>}
          </NavLink>
          <MenuButton open={menu.open} toggle={menu.toggle} />
        </div>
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
          <>
            {tenant.role === "OWNER" && <TrialNotice />}
            <PageErrorBoundary resetKey={pathname}><Outlet /></PageErrorBoundary>
          </>
        )}
      </main>
    </div>
  );
}

export function useIsManager() {
  return isManager(useAuth().session?.active_tenant?.role ?? null);
}
