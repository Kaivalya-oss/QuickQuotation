import { useState } from "react";
import { Navigate, useNavigate } from "react-router-dom";
import { ApiError } from "../api/client";
import { useAuth } from "../auth/AuthContext";
import { roleLabel } from "../components/format";
import { ThemeSwitch } from "../components/theme";

export function SelectShowroom() {
  const { session, selectShowroom, signOut } = useAuth();
  const navigate = useNavigate();
  const [error, setError] = useState<string | null>(null);
  if (!session) return <Navigate to="/login" replace />;

  async function choose(tenantId: string) {
    setError(null);
    try {
      await selectShowroom(tenantId);
      navigate("/", { replace: true });
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Couldn't open that showroom.");
    }
  }

  return (
    <main className="auth-page">
      <div className="auth-theme"><ThemeSwitch compact /></div>
      <div className="card auth-card">
        <h1 className="brand">Choose a showroom</h1>
        {session.tenants.length === 0 && (
          <p className="muted">You aren't an active member of any showroom. Ask an Owner to invite you.</p>
        )}
        <ul className="choice-list">
          {session.tenants.map((t) => (
            <li key={t.tenant_id}>
              <button onClick={() => choose(t.tenant_id)}>
                <strong>{t.name}</strong>
                <span className="muted">{roleLabel(t.role)}</span>
              </button>
            </li>
          ))}
        </ul>
        {error && <p className="error" role="alert">{error}</p>}
        <button className="link" onClick={signOut}>Sign out</button>
      </div>
    </main>
  );
}
