import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { Link, useNavigate } from "react-router-dom";
import { ApiError, api } from "../api/client";
import { useAuth } from "../auth/AuthContext";
import { ThemeSwitch } from "../components/theme";

/** Password-reset landing screen: scrubs the token from the URL immediately and sets no-referrer. */
export function ResetPassword() {
  const { session, signOut } = useAuth();
  const navigate = useNavigate();
  const [token] = useState(() => new URLSearchParams(window.location.search).get("token") ?? "");

  useEffect(() => {
    if (window.location.search || window.location.hash) {
      window.history.replaceState(null, "", window.location.pathname);
    }
    const prior = document.querySelector('meta[name="referrer"]') as HTMLMetaElement | null;
    const prevContent = prior?.content ?? null;
    const meta = prior ?? document.createElement("meta");
    meta.name = "referrer";
    meta.content = "no-referrer";
    if (!prior) document.head.appendChild(meta);
    return () => {
      if (!prior) meta.remove();
      else if (prevContent !== null) meta.content = prevContent;
    };
  }, []);

  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [invalidToken, setInvalidToken] = useState(false);
  const [busy, setBusy] = useState(false);

  if (!token) {
    return (
      <Shell>
        <h2>Reset link incomplete</h2>
        <p className="muted small">Open the link from your password reset email again, or request a new one.</p>
        <Link className="primary" to="/forgot-password" style={{ textAlign: "center" }}>Request a new link</Link>
        <Link className="muted small" to="/login">Back to sign in</Link>
      </Shell>
    );
  }

  const mismatch = confirm.length > 0 && confirm !== password;

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (password !== confirm) {
      setError("The passwords don't match.");
      return;
    }
    setError(null);
    setBusy(true);
    try {
      await api("/api/v1/showroom/auth/reset-password", {
        body: { token, new_password: password },
      });
      if (session) await signOut();
      navigate("/login", { replace: true, state: { resetSuccess: true } });
    } catch (err) {
      if (err instanceof ApiError && err.code === "RESET_TOKEN_INVALID") {
        setInvalidToken(true);
      }
      setError(err instanceof ApiError ? err.message : "Couldn't reach QuickQuotation. Check your connection.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Shell>
      {invalidToken ? (
        <div className="stack">
          <h2>Reset link expired or used</h2>
          <p className="error" role="alert">{error}</p>
          <Link className="primary" to="/forgot-password" style={{ textAlign: "center" }}>Request a new reset link</Link>
          <Link className="muted small" to="/login">Back to sign in</Link>
        </div>
      ) : (
        <form className="stack" onSubmit={submit} noValidate>
          <h2>Choose a new password</h2>
          <p className="muted small">Enter a new password for your QuickQuotation showroom account.</p>
          <label>
            New password
            <input type="password" autoComplete="new-password" value={password}
              onChange={(e) => setPassword(e.target.value)} required autoFocus />
            <span className="muted small">At least 12 characters. A short sentence works well.</span>
          </label>
          <label>
            Type it again
            <input type="password" autoComplete="new-password" value={confirm}
              onChange={(e) => setConfirm(e.target.value)} required />
            {mismatch && <span className="error small">The passwords don't match.</span>}
          </label>
          {error && <p className="error" role="alert">{error}</p>}
          <button className="primary" type="submit"
            disabled={busy || password.length === 0 || confirm.length === 0 || mismatch}>
            {busy ? "Resetting…" : "Reset password"}
          </button>
          <Link className="muted small" to="/login">Back to sign in</Link>
        </form>
      )}
    </Shell>
  );
}

function Shell({ children }: { children: ReactNode }) {
  return (
    <main className="auth-page">
      <div className="auth-theme"><ThemeSwitch compact /></div>
      <div className="card auth-card stack">
        <h1 className="brand">QuickQuotation</h1>
        {children}
      </div>
    </main>
  );
}
