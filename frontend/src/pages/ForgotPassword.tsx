import { useMutation } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { ApiError, api } from "../api/client";
import { useAuth } from "../auth/AuthContext";
import { AuthShell } from "../components/AuthShell";
import { ErrorText } from "../components/ui";

const URL_BASE = "/api/v1/showroom/auth/password-reset";

/** Asks for a reset link. The answer is the same whether or not the address has an account. */
export function ForgotPassword() {
  const [email, setEmail] = useState("");
  const ask = useMutation({ mutationFn: () => api<{ expires_in_minutes: number }>(URL_BASE, { body: { email: email.trim() } }) });

  if (ask.data) {
    return (
      <AuthShell>
        <h2>Check your email</h2>
        <p>If {email.trim()} has a QuickQuotation account, a link to choose a new password is on its way. It works for{" "}
          {ask.data.expires_in_minutes} minutes.</p>
        <p className="muted small">Nothing after a few minutes? Look in your spam folder, and check that this is the address
          you sign in with. If you were invited but never joined, ask for a new invitation instead.</p>
        <button type="button" className="link" onClick={() => ask.reset()}>Try another address</button>
        <Link className="auth-link small" to="/login">Back to sign in</Link>
      </AuthShell>
    );
  }
  return (
    <AuthShell>
      <form className="stack" onSubmit={(e) => { e.preventDefault(); ask.mutate(); }}>
        <h2>Forgot your password?</h2>
        <p className="muted small">We'll email you a link to choose a new one.</p>
        <label>
          Email
          <input type="email" autoComplete="username" value={email} onChange={(e) => setEmail(e.target.value)} required autoFocus />
        </label>
        <ErrorText error={ask.error} />
        <button className="primary" type="submit" disabled={ask.isPending || !email.trim()}>
          {ask.isPending ? "Sending…" : "Send me a link"}
        </button>
        <Link className="auth-link small" to="/login">Back to sign in</Link>
      </form>
    </AuthShell>
  );
}

/** Where the emailed link lands. */
export function ResetPassword() {
  const { session, signOut } = useAuth();
  const navigate = useNavigate();
  // Read the token once, then take it out of the address bar and history so it isn't left lying around.
  const [token] = useState(() => new URLSearchParams(window.location.search).get("token") ?? "");
  useEffect(() => {
    if (window.location.search) window.history.replaceState(null, "", window.location.pathname);
  }, []);
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const save = useMutation({
    mutationFn: () => api(`${URL_BASE}/confirm`, { body: { token, password } }),
    onSuccess: async () => {
      if (session) await signOut(); // the server has just ended every session
      navigate("/login", { replace: true, state: { passwordChanged: true } });
    },
  });

  if (!token || (save.error instanceof ApiError && save.error.code === "RESET_LINK_INVALID")) {
    return (
      <AuthShell>
        <h2>This link doesn't work any more</h2>
        <p className="muted">Reset links work once and expire after an hour. Ask for a new one and use the newest email.</p>
        <Link className="button primary" to="/forgot-password">Get a new link</Link>
      </AuthShell>
    );
  }
  const mismatch = confirm.length > 0 && confirm !== password;
  return (
    <AuthShell>
      <form className="stack" onSubmit={(e) => { e.preventDefault(); save.mutate(); }}>
        <h2>Choose a new password</h2>
        <p className="muted small">You'll be signed out on all your devices.</p>
        <label>
          New password
          <input type="password" autoComplete="new-password" value={password} onChange={(e) => setPassword(e.target.value)}
            required autoFocus />
          <span className="muted small">At least 12 characters. A short sentence works well.</span>
        </label>
        <label>
          Type it again
          <input type="password" autoComplete="new-password" value={confirm} onChange={(e) => setConfirm(e.target.value)} required />
          {mismatch && <span className="error small">The passwords don't match.</span>}
        </label>
        <ErrorText error={save.error} />
        <button className="primary" type="submit" disabled={save.isPending || password.length < 12 || password !== confirm}>
          {save.isPending ? "Saving…" : "Change password"}
        </button>
      </form>
    </AuthShell>
  );
}
