import { Component, type ErrorInfo, type ReactNode } from "react";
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

/** If a page fails while rendering, only that page shows an error; the menu and the rest of the app keep working. */
export class PageErrorBoundary extends Component<{ children: ReactNode; resetKey: string }, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error("Page failed to render", error, info.componentStack);
  }

  componentDidUpdate(prev: { resetKey: string }) {
    if (prev.resetKey !== this.props.resetKey && this.state.failed) this.setState({ failed: false });
  }

  render() {
    if (this.state.failed) {
      return (
        <div className="card notice">
          <h2>Something went wrong on this page</h2>
          <p className="muted">Try again, or go to another page from the menu. Nothing you saved has been lost.</p>
          <button onClick={() => this.setState({ failed: false })}>Try again</button>
        </div>
      );
    }
    return this.props.children;
  }
}
