import { useState, type FormEvent } from "react";
import { Link, Navigate } from "react-router-dom";
import { ApiError, api } from "../api/client";
import { useAuth } from "../auth/AuthContext";
import { ThemeSwitch } from "../components/theme";

export function ForgotPassword() {
  const { session } = useAuth();
  const [email, setEmail] = useState("");
  const [sentMessage, setSentMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  if (session) return <Navigate to={session.active_tenant ? "/" : "/select-showroom"} replace />;

  async function submit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setBusy(true);
    try {
      const data = await api<{ message: string }>("/api/v1/showroom/auth/forgot-password", {
        body: { email: email.trim() },
      });
      setSentMessage(data.message);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Couldn't reach QuickQuotation. Check your connection.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="auth-page">
      <div className="auth-theme"><ThemeSwitch compact /></div>
      <div className="card auth-card stack">
        <h1 className="brand">QuickQuotation</h1>
        {sentMessage ? (
          <>
            <h2>Check your email</h2>
            <p className="muted small" role="status">{sentMessage}</p>
            <p className="muted small">Reset links expire after 60 minutes.</p>
            <Link className="primary" to="/login" style={{ textAlign: "center" }}>Back to sign in</Link>
          </>
        ) : (
          <form className="stack" onSubmit={submit} noValidate>
            <h2>Reset your password</h2>
            <p className="muted small">Enter your registered showroom email address and we will send you a reset link.</p>
            <label>
              Email
              <input type="email" autoComplete="username" value={email} onChange={(e) => setEmail(e.target.value)}
                required autoFocus />
            </label>
            {error && <p className="error" role="alert">{error}</p>}
            <button className="primary" type="submit" disabled={busy || !email.trim()}>
              {busy ? "Sending…" : "Send reset link"}
            </button>
            <Link className="muted small" to="/login">Back to sign in</Link>
          </form>
        )}
      </div>
    </main>
  );
}
