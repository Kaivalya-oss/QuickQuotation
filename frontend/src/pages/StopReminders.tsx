import { useMutation, useQuery } from "@tanstack/react-query";
import { useParams } from "react-router-dom";
import { api } from "../api/client";
import { ErrorText } from "../components/ui";

/** Where the "stop" link in a reminder email lands. The reader is a customer: no account, no sign-in. */
export function StopReminders() {
  const { tenant, token } = useParams();
  const url = `/api/v1/public/reminders/${tenant}/${token}`;
  const q = useQuery({ queryKey: ["stop-reminders", token], retry: false,
    queryFn: () => api<{ showroom: string; stopped: boolean }>(url) });
  const stop = useMutation({ mutationFn: () => api(`${url}/stop`, { method: "POST" }) });
  return (
    <div className="auth-page">
      <div className="card auth-card stack">
        {q.isLoading ? <p className="muted">Loading…</p> : !q.data ? (
          <><h2>This link doesn't work</h2><p className="muted">Open the link from the email again, or contact the showroom.</p></>
        ) : stop.isSuccess || q.data.stopped ? (
          <><h2>Reminders stopped</h2><p>{q.data.showroom} won't email you automatic reminders any more.</p></>
        ) : (
          <>
            <h2>Stop reminders from {q.data.showroom}?</h2>
            <p className="muted">You'll no longer get automatic emails about quotations expiring or test rides.</p>
            <button className="primary" disabled={stop.isPending} onClick={() => stop.mutate()}>Stop reminders</button>
            <ErrorText error={stop.error} />
          </>
        )}
      </div>
    </div>
  );
}
