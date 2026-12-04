import QRCode from "qrcode";
import { useEffect, useState, type FormEvent } from "react";
import { Navigate } from "react-router-dom";
import { ApiError, type Tokens } from "../../api/client";
import { ThemeSwitch } from "../../components/theme";
import { A, api } from "../api";
import { useAdminAuth } from "../auth";

type Step =
  | { kind: "password" }
  | { kind: "verify"; mfaToken: string }
  | { kind: "enroll"; enrollToken: string }
  | { kind: "codes"; tokens: Tokens; codes: string[] };

const message = (err: unknown) =>
  err instanceof ApiError ? err.message : "Couldn't reach QuickQuotation. Check your connection.";

/** A challenge token that expired (or was refused) means starting over from the password. */
const challengeEnded = (err: unknown) =>
  err instanceof ApiError && err.status === 401 && err.code !== "MFA_INVALID_CODE";

export function AdminLogin() {
  const { admin, completeSignIn, setRecoveryCodesLeft } = useAdminAuth();
  const [step, setStep] = useState<Step>({ kind: "password" });
  const [notice, setNotice] = useState<string | null>(null);

  // Tokens from enrolment are held back until the recovery codes are saved, so admin stays null until then.
  if (admin) return <Navigate to="/" replace />;

  const restart = (why: string) => { setNotice(why); setStep({ kind: "password" }); };

  return (
    <main className="auth-page">
      <div className="auth-theme"><ThemeSwitch compact /></div>
      <div className="card auth-card">
        <h1 className="brand">QuickQuotation</h1>
        <p className="muted">Platform Admin</p>
        {notice && step.kind === "password" && <p className="warn-text" role="status">{notice}</p>}
        {step.kind === "password" && (
          <PasswordStep onNext={(s) => { setNotice(null); setStep(s); }} />
        )}
        {step.kind === "verify" && (
          <VerifyStep mfaToken={step.mfaToken} onRestart={restart}
            onDone={async (tokens, left) => { setRecoveryCodesLeft(left); await completeSignIn(tokens); }} />
        )}
        {step.kind === "enroll" && (
          <EnrollStep enrollToken={step.enrollToken} onRestart={restart}
            onDone={(tokens, codes) => setStep({ kind: "codes", tokens, codes })} />
        )}
        {step.kind === "codes" && <RecoveryCodes codes={step.codes} onContinue={() => completeSignIn(step.tokens)} />}
      </div>
    </main>
  );
}

function PasswordStep({ onNext }: { onNext: (s: Step) => void }) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setBusy(true);
    try {
      const r = await api<{ mfa_token?: string; enroll_token?: string }>(`${A}/auth/login`,
        { body: { email: email.trim(), password } });
      if (r.enroll_token) onNext({ kind: "enroll", enrollToken: r.enroll_token });
      else if (r.mfa_token) onNext({ kind: "verify", mfaToken: r.mfa_token });
    } catch (err) {
      setError(message(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="stack" onSubmit={submit} noValidate>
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
        {busy ? "Checking…" : "Continue"}
      </button>
    </form>
  );
}

function CodeInput({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  return (
    <label>
      6-digit code from your authenticator app
      <input inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]{6}" maxLength={6} value={value}
        onChange={(e) => onChange(e.target.value.replace(/\D/g, ""))} required autoFocus />
    </label>
  );
}

function VerifyStep({ mfaToken, onDone, onRestart }: {
  mfaToken: string; onDone: (t: Tokens, recoveryLeft: number | null) => Promise<void>; onRestart: (why: string) => void;
}) {
  const [useRecovery, setUseRecovery] = useState(false);
  const [code, setCode] = useState("");
  const [recovery, setRecovery] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setBusy(true);
    try {
      const r = await api<Tokens & { recovery_codes_remaining?: number }>(`${A}/auth/mfa/verify`, {
        body: useRecovery ? { mfa_token: mfaToken, recovery_code: recovery.trim() } : { mfa_token: mfaToken, code },
      });
      await onDone(r, r.recovery_codes_remaining ?? null);
    } catch (err) {
      if (challengeEnded(err)) onRestart("That took too long. Sign in again.");
      else setError(message(err));
      setBusy(false);
    }
  }

  return (
    <form className="stack" onSubmit={submit} noValidate>
      <h2>Two-step verification</h2>
      {useRecovery ? (
        <label>
          Recovery code
          <input autoComplete="off" value={recovery} onChange={(e) => setRecovery(e.target.value)} required autoFocus />
        </label>
      ) : (
        <CodeInput value={code} onChange={setCode} />
      )}
      {error && <p className="error" role="alert">{error}</p>}
      <button className="primary" type="submit"
        disabled={busy || (useRecovery ? recovery.trim().length < 6 : code.length !== 6)}>
        {busy ? "Verifying…" : "Verify"}
      </button>
      <button type="button" className="link" onClick={() => { setUseRecovery(!useRecovery); setError(null); }}>
        {useRecovery ? "Use the authenticator app instead" : "Lost your phone? Use a recovery code"}
      </button>
    </form>
  );
}

// Starting enrolment issues a new secret each time, so a second call (React's development double-render) would leave
// the QR code showing a secret the server no longer holds. One request per enrol token, shared.
const enrolments = new Map<string, Promise<{ otpauth_uri: string; secret_display: string }>>();
const startEnrolment = (token: string) => {
  if (!enrolments.has(token)) {
    enrolments.set(token, api(`${A}/auth/mfa/enroll/start`, { body: { enroll_token: token } }));
  }
  return enrolments.get(token)!;
};

function EnrollStep({ enrollToken, onDone, onRestart }: {
  enrollToken: string; onDone: (t: Tokens, codes: string[]) => void; onRestart: (why: string) => void;
}) {
  const [setup, setSetup] = useState<{ qr: string; secret: string } | null>(null);
  const [code, setCode] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let live = true;
    startEnrolment(enrollToken)
      .then(async (r) => {
        const qr = await QRCode.toDataURL(r.otpauth_uri, { margin: 1, width: 200 });
        if (live) setSetup({ qr, secret: r.secret_display });
      })
      .catch((err) => { if (live) { if (challengeEnded(err)) onRestart("That took too long. Sign in again."); else setError(message(err)); } });
    return () => { live = false; };
  }, [enrollToken]); // onRestart changes identity every render; the request is per token

  async function submit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setBusy(true);
    try {
      const r = await api<Tokens & { recovery_codes: string[] }>(`${A}/auth/mfa/enroll/confirm`,
        { body: { enroll_token: enrollToken, code } });
      onDone(r, r.recovery_codes);
    } catch (err) {
      if (challengeEnded(err)) onRestart("That took too long. Sign in again.");
      else setError(message(err));
      setBusy(false);
    }
  }

  return (
    <form className="stack" onSubmit={submit} noValidate>
      <h2>Set up two-step verification</h2>
      <p className="muted small">
        Platform Admin sign-in needs a code from an authenticator app (Google Authenticator, Microsoft Authenticator,
        1Password and similar). Scan this code with the app, then enter the 6-digit code it shows.
      </p>
      {setup ? (
        <>
          <img className="qr" src={setup.qr} alt="QR code for your authenticator app" width={200} height={200} />
          <details>
            <summary className="small">Can't scan? Enter this key instead</summary>
            <code className="secret">{setup.secret}</code>
          </details>
          <CodeInput value={code} onChange={setCode} />
        </>
      ) : (
        !error && <p className="muted">Preparing…</p>
      )}
      {error && <p className="error" role="alert">{error}</p>}
      <button className="primary" type="submit" disabled={busy || !setup || code.length !== 6}>
        {busy ? "Checking…" : "Turn on and sign in"}
      </button>
    </form>
  );
}

function RecoveryCodes({ codes, onContinue }: { codes: string[]; onContinue: () => Promise<void> }) {
  const [saved, setSaved] = useState(false);
  const [busy, setBusy] = useState(false);

  function downloadCodes() {
    const text = `QuickQuotation Platform Admin recovery codes\nEach code works once.\n\n${codes.join("\n")}\n`;
    const url = URL.createObjectURL(new Blob([text], { type: "text/plain" }));
    const a = document.createElement("a");
    a.href = url;
    a.download = "quickquotation-admin-recovery-codes.txt";
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 10_000);
  }

  return (
    <div className="stack">
      <h2>Save your recovery codes</h2>
      <p className="muted small">
        If you lose your phone, each of these codes signs you in once. They're shown only now. Keep them somewhere
        safe, away from this computer.
      </p>
      <ul className="recovery-codes">{codes.map((c) => <li key={c}><code>{c}</code></li>)}</ul>
      <div className="actions">
        <button type="button" onClick={downloadCodes}>Download</button>
        <button type="button" onClick={() => navigator.clipboard?.writeText(codes.join("\n"))}>Copy</button>
      </div>
      <label className="check">
        <input type="checkbox" checked={saved} onChange={(e) => setSaved(e.target.checked)} />
        I've saved these codes
      </label>
      <button className="primary" disabled={!saved || busy}
        onClick={async () => { setBusy(true); await onContinue(); }}>
        Continue
      </button>
    </div>
  );
}
