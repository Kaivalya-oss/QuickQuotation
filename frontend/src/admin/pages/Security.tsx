import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { when } from "../../components/format";
import { ErrorText, PageHeader } from "../../components/ui";
import { A, api, clearTokens } from "../api";
import { useAdminAuth } from "../auth";

interface AdminSession {
  id: string;
  created_at: string;
  last_used_at: string | null;
  ip: string | null;
  user_agent: string | null;
  current: boolean;
}

/** A short, readable description of a browser from its user-agent string. */
function browserOf(ua: string | null): string {
  if (!ua) return "Unknown browser";
  const browser = /Edg\//.test(ua) ? "Edge" : /Firefox\//.test(ua) ? "Firefox" : /Chrome\//.test(ua) ? "Chrome"
    : /Safari\//.test(ua) ? "Safari" : "Browser";
  const os = /Windows/.test(ua) ? "Windows" : /Android/.test(ua) ? "Android" : /iPhone|iPad/.test(ua) ? "iOS"
    : /Mac OS X/.test(ua) ? "macOS" : /Linux/.test(ua) ? "Linux" : "";
  return os ? `${browser} on ${os}` : browser;
}

export function Security() {
  const qc = useQueryClient();
  const { signOut } = useAdminAuth();
  const q = useQuery({ queryKey: ["sessions"], queryFn: () => api<AdminSession[]>(`${A}/auth/sessions`) });
  const revoke = useMutation({
    mutationFn: (id: string) => api(`${A}/auth/sessions/${id}/revoke`, { method: "POST" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["sessions"] }),
  });
  const everywhere = useMutation({
    mutationFn: () => api(`${A}/auth/logout-all`, { method: "POST" }),
    onSuccess: async () => { clearTokens(); await signOut(); },
  });

  return (
    <div className="stack">
      <PageHeader title="Security" />
      <section className="card">
        <div className="page-head">
          <h2>Where you're signed in</h2>
          <div className="actions">
            <button className="danger" disabled={everywhere.isPending}
              onClick={() => { if (confirm("Sign out of every browser, including this one?")) everywhere.mutate(); }}>
              Sign out everywhere
            </button>
          </div>
        </div>
        <p className="muted small">If you see a sign-in you don't recognise, end it.</p>
        <ErrorText error={q.error || revoke.error || everywhere.error} />
        {q.data && (
          <table>
            <thead><tr><th>Browser</th><th>IP address</th><th>Signed in</th><th>Last active</th><th /></tr></thead>
            <tbody>
              {q.data.map((s) => (
                <tr key={s.id}>
                  <td>{browserOf(s.user_agent)}{s.current && <>{" "}<span className="status green small">This browser</span></>}</td>
                  <td className="small">{s.ip ?? "—"}</td>
                  <td className="small">{when(s.created_at)}</td>
                  <td className="small">{when(s.last_used_at ?? s.created_at)}</td>
                  <td>{!s.current && <button onClick={() => revoke.mutate(s.id)} disabled={revoke.isPending}>End</button>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>
      <section className="card">
        <h2>Two-step verification</h2>
        <p className="muted small">
          On. Each sign-in needs your password and a code from your authenticator app. If you lose both your phone and
          your recovery codes, two-step verification can only be reset by someone with access to the server.
        </p>
      </section>
    </div>
  );
}
