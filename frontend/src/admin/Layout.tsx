import { useQuery } from "@tanstack/react-query";
import { NavLink, Navigate, Outlet, useLocation } from "react-router-dom";
import { PageErrorBoundary } from "../components/ErrorBoundary";
import { MenuButton, useMobileMenu } from "../components/mobileMenu";
import { ThemeSwitch } from "../components/theme";
import { A, api } from "./api";
import { useAdminAuth } from "./auth";

const NAV = [
  { to: "/", label: "Overview" },
  { to: "/showrooms", label: "Showrooms" },
  { to: "/subscriptions", label: "Subscriptions" },
  { to: "/plans", label: "Plans" },
  { to: "/plan-requests", label: "Plan requests" },
  { to: "/credits", label: "Messages & credits" },
  { to: "/legal-requests", label: "Legal requests" },
  { to: "/activity", label: "Activity" },
  { to: "/security", label: "Security" },
];

export function usePendingLegalRequests() {
  const signedIn = !!useAdminAuth().admin;
  return useQuery({
    queryKey: ["legal-requests", "PENDING"],
    queryFn: () => api<unknown[]>(`${A}/legal-identity-requests?status=PENDING`),
    enabled: signedIn,
    refetchInterval: 120_000,
  });
}

export function usePendingPlanRequests() {
  const signedIn = !!useAdminAuth().admin;
  return useQuery({
    queryKey: ["plan-requests", "PENDING"],
    queryFn: () => api<unknown[]>(`${A}/plan-requests?status=PENDING`),
    enabled: signedIn,
    refetchInterval: 120_000,
  });
}

/** Online payments that couldn't be applied and need a decision. */
export function useStuckPayments() {
  const signedIn = !!useAdminAuth().admin;
  return useQuery({
    queryKey: ["online-payments", "ATTENTION"],
    queryFn: () => api<StuckPayment[]>(`${A}/online-payments?status=ATTENTION`),
    enabled: signedIn,
    refetchInterval: 120_000,
  });
}

export interface StuckPayment {
  id: string; tenant_id: string; showroom: string; kind: string; plan_code: string | null; credits: number | null;
  amount: string; paid_at: string; problem: string; provider_payment_id: string;
}

export function AdminLayout() {
  const { admin, signOut, recoveryCodesLeft, setRecoveryCodesLeft } = useAdminAuth();
  const { pathname } = useLocation();
  const waiting: Record<string, number | undefined> = {
    "/legal-requests": usePendingLegalRequests().data?.length, "/plan-requests": usePendingPlanRequests().data?.length,
    "/credits": useStuckPayments().data?.length };
  const menu = useMobileMenu();

  if (!admin) return <Navigate to="/login" replace />;

  return (
    <div className="shell">
      <aside className={menu.className} id="side-menu">
        <div className="mobile-bar">
          <strong>Platform Admin</strong>
          <MenuButton open={menu.open} toggle={menu.toggle}
            alert={Object.values(waiting).reduce<number>((a, n) => a + (n ?? 0), 0)} />
        </div>
        <div className="brand">QuickQuotation</div>
        <div className="showroom">
          <strong>Platform Admin</strong>
        </div>
        <nav>
          {NAV.map((n) => (
            <NavLink key={n.to} to={n.to} end={n.to === "/"}>
              {n.label}
              {!!waiting[n.to] && <span className="badge">{waiting[n.to]}</span>}
            </NavLink>
          ))}
        </nav>
        <div className="sidebar-foot">
          <ThemeSwitch compact />
          <span className="muted small">{admin.email}</span>
          <button className="link" onClick={signOut}>Sign out</button>
        </div>
      </aside>
      <main className="content">
        {recoveryCodesLeft !== null && (
          <div className="card notice warn" role="status">
            <p>
              You signed in with a recovery code. {recoveryCodesLeft === 0 ? "You have none left" :
                `You have ${recoveryCodesLeft} left`}. If you've lost your authenticator, ask for two-step verification
              to be reset with the server's admin bootstrap command, then set it up again.
            </p>
            <button className="link" onClick={() => setRecoveryCodesLeft(null)}>Dismiss</button>
          </div>
        )}
        <PageErrorBoundary resetKey={pathname}><Outlet /></PageErrorBoundary>
      </main>
    </div>
  );
}
