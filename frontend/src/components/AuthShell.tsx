import type { ReactNode } from "react";
import { ThemeSwitch } from "./theme";

/** The centred card around every page that comes before signing in. */
export function AuthShell({ children }: { children: ReactNode }) {
  return (
    <main className="auth-page">
      <div className="auth-theme"><ThemeSwitch compact /></div>
      <div className="card auth-card">
        <h1 className="brand">QuickQuotation</h1>
        {children}
      </div>
    </main>
  );
}
