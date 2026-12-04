import type { ReactNode } from "react";
import { useAuth, type Role } from "../auth/AuthContext";

/** Shows a page only to the roles that can use it. (The API refuses everyone else regardless; this just says so
 * plainly instead of showing an empty page with an error.) */
export function RequireRole({ roles, children }: { roles: Role[]; children: ReactNode }) {
  const role = useAuth().session?.active_tenant?.role;
  if (!role || !roles.includes(role)) {
    return (
      <div className="card notice">
        <h2>Not available</h2>
        <p className="muted">This page is for {roles.map((r) => r === "OWNER" ? "Owners" : r === "HEAD_OF_SALES"
          ? "Heads of Sales" : "Salespersons").join(" and ")}.</p>
      </div>
    );
  }
  return <>{children}</>;
}

export { PageErrorBoundary } from "./ErrorBoundary";
