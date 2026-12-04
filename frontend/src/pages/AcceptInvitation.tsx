import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { useNavigate } from "react-router-dom";
import { ApiError, api, type Tokens } from "../api/client";
import { useAuth, type Session } from "../auth/AuthContext";
import { ThemeSwitch } from "../components/theme";

/** Where an invitation email's link lands: set a password (or use an existing account's) and join the showroom. */
export function AcceptInvitation() {
  const { session, adoptSession, signOut } = useAuth();
  const navigate = useNavigate();
  // Read the token once, then take it out of the address bar and history so it isn't left lying around.
  const [token] = useState(() => new URLSearchParams(window.location.search).get("token") ?? "");
  useEffect(() => {
    if (window.location.search) window.history.replaceState(null, "", window.location.pathname);
  }, []);

  const [existing, setExisting] = useState(false);
  const [fullName, setFullName] = useState("");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  if (!token) {
    return (
      <Shell>
        <h2>Invitation link incomplete</h2>
        <p className="muted">Open the link from your invitation email again, or ask for a new invitation.</p>
      </Shell>
    );
  }

  if (session) {
    return (
      <Shell>
        <h2>You're signed in as {session.user.email}</h2>
        <p className="muted">To accept this invitation, sign out first. You'll come straight back here.</p>
        <button className="primary" onClick={() => signOut()}>Sign out and continue</button>
      </Shell>
    );
  }

  const mismatch = !existing && confirm.length > 0 && confirm !== password;

  async function submit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setBusy(true);
    try {
      const data = await api<Session & Tokens>("/api/v1/showroom/invitations/accept", {
        body: { token, password, full_name: existing ? null : fullName.trim() || null },
      });
      const s = adoptSession(data);
      navigate(s.active_tenant ? "/" : "/select-showroom", { replace: true });
    } catch (err) {
      if (err instanceof ApiError && err.code === "INVITATION_PASSWORD_MISMATCH") {
        setExisting(true);
        setPassword("");
      }
      setError(err instanceof ApiError ? err.message : "Couldn't reach QuickQuotation. Check your connection.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Shell>
      <form className="stack" onSubmit={submit} noValidate>
        <h2>{existing ? "Join with your account" : "Accept your invitation"}</h2>
        <p className="muted small">
          {existing
            ? "You already have a QuickQuotation account. Enter its password to add this showroom to it."
            : "Set up your account to join the showroom."}
        </p>
        {!existing && (
          <label>
            Your name
            <input autoComplete="name" value={fullName} onChange={(e) => setFullName(e.target.value)} required
              maxLength={120} autoFocus />
          </label>
        )}
        <label>
          {existing ? "Password" : "Choose a password"}
          <input type="password" autoComplete={existing ? "current-password" : "new-password"} value={password}
            onChange={(e) => setPassword(e.target.value)} required autoFocus={existing} />
          {!existing && <span className="muted small">At least 12 characters. A short sentence works well.</span>}
        </label>
        {!existing && (
          <label>
            Type it again
            <input type="password" autoComplete="new-password" value={confirm}
              onChange={(e) => setConfirm(e.target.value)} required />
            {mismatch && <span className="error small">The passwords don't match.</span>}
          </label>
        )}
        {error && <p className="error" role="alert">{error}</p>}
        <button className="primary" type="submit"
          disabled={busy || !password || (!existing && (!fullName.trim() || password !== confirm || password.length < 12))}>
          {busy ? "Joining…" : "Join showroom"}
        </button>
        <button type="button" className="link" onClick={() => { setExisting(!existing); setError(null); }}>
          {existing ? "I'm new to QuickQuotation" : "I already have a QuickQuotation account"}
        </button>
      </form>
    </Shell>
  );
}

function Shell({ children }: { children: ReactNode }) {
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
