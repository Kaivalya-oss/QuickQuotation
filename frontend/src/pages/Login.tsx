import { useState, type FormEvent } from "react";
import { Link, Navigate, useLocation, useNavigate } from "react-router-dom";
import { ApiError } from "../api/client";
import { useAuth } from "../auth/AuthContext";
import { ThemeSwitch } from "../components/theme";

export function Login() {
  const { session, signIn } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const resetSuccess = Boolean((location.state as { resetSuccess?: boolean } | null)?.resetSuccess);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  if (session) return <Navigate to={session.active_tenant ? "/" : "/select-showroom"} replace />;

  async function submit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setBusy(true);
    try {
      const s = await signIn(email.trim(), password);
      navigate(s.active_tenant ? "/" : "/select-showroom", { replace: true });
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Couldn't reach QuickQuotation. Check your connection.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="auth-page">
      <div className="auth-theme"><ThemeSwitch compact /></div>
      <form className="card auth-card" onSubmit={submit} noValidate>
        <h1 className="brand">QuickQuotation</h1>
        <p className="muted">Sign in to your showroom</p>
        {resetSuccess && <p className="small" role="status">Your password has been reset. Sign in with your new password.</p>}
        <label>
          Email
          <input type="email" autoComplete="username" value={email} onChange={(e) => setEmail(e.target.value)}
            required autoFocus />
        </label>
        <label>
          Password
          <input type="password" autoComplete="current-password" value={password}
            onChange={(e) => setPassword(e.target.value)} required />
        </label>
        {error && <p className="error" role="alert">{error}</p>}
        <button className="primary" type="submit" disabled={busy || !email || !password}>
          {busy ? "Signing in…" : "Sign in"}
        </button>
        <Link className="muted small" to="/forgot-password">Forgot password?</Link>
      </form>
    </main>
  );
}
