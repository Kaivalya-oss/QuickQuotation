import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";
import { titleCase, when } from "../../components/format";
import { Empty, ErrorText, Modal, PageHeader, Status } from "../../components/ui";
import { A, api } from "../api";

interface Request {
  id: string;
  tenant_id: string;
  showroom: string;
  from_plan: string | null;
  to_plan: string;
  note: string | null;
  status: string;
  decided_reason: string | null;
  created_at: string;
  subscription_status: string | null;
}

const STATUSES = ["PENDING", "APPROVED", "REJECTED", "WITHDRAWN"];

export function PlanRequests() {
  const qc = useQueryClient();
  const [status, setStatus] = useState("PENDING");
  const [declining, setDeclining] = useState<Request | null>(null);
  const [reason, setReason] = useState("");
  const q = useQuery({ queryKey: ["plan-requests", status], queryFn: () => api<Request[]>(`${A}/plan-requests?status=${status}`) });
  const refresh = () => ["plan-requests", "showrooms", "showroom", "subscriptions", "dashboard", "activity"]
    .forEach((k) => qc.invalidateQueries({ queryKey: [k] }));
  const approve = useMutation({
    mutationFn: (id: string) => api(`${A}/plan-requests/${id}/approve`, { method: "POST" }), onSettled: refresh });
  const reject = useMutation({
    mutationFn: () => api(`${A}/plan-requests/${declining!.id}/reject`, { body: { reason: reason.trim() } }),
    onSuccess: () => { setDeclining(null); setReason(""); refresh(); } });

  return (
    <div className="stack">
      <PageHeader title="Plan requests" />
      <section className="card">
        <p className="muted small">Owners ask here to change plan. Approving switches the plan straight away; record the
          payment on the showroom's page. A showroom that has never paid stays on its Advanced trial, or read-only once that ends, until its first payment.</p>
        <div className="tabs" role="tablist">
          {STATUSES.map((s) => (
            <button key={s} type="button" role="tab" aria-selected={status === s} className={status === s ? "on" : ""}
              onClick={() => setStatus(s)}>{titleCase(s)}</button>
          ))}
        </div>
        <ErrorText error={q.error ?? approve.error} />
        {q.data && (q.data.length === 0 ? <Empty>No {status.toLowerCase()} requests.</Empty> : (
          <table>
            <thead><tr><th>Showroom</th><th>Wants</th><th>Subscription</th><th>Asked</th><th>Note</th><th /></tr></thead>
            <tbody>
              {q.data.map((r) => (
                <tr key={r.id}>
                  <td><Link to={`/showrooms/${r.tenant_id}`}>{r.showroom}</Link></td>
                  <td>{r.from_plan ?? "No plan"} → <strong>{r.to_plan}</strong></td>
                  <td>{r.subscription_status ? <Status value={r.subscription_status} /> : "—"}</td>
                  <td className="small">{when(r.created_at)}</td>
                  <td className="small">{r.note ?? "—"}{r.decided_reason && <div className="muted">Declined: {r.decided_reason}</div>}</td>
                  <td>{r.status === "PENDING" && (
                    <div className="actions">
                      <button className="primary" disabled={approve.isPending} onClick={() => approve.mutate(r.id)}>Approve</button>
                      <button onClick={() => { reject.reset(); setDeclining(r); }}>Decline…</button>
                    </div>
                  )}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ))}
      </section>
      {declining && (
        <Modal open submitLabel="Decline" title={`Decline ${declining.showroom}'s request`} onClose={() => setDeclining(null)} busy={reject.isPending}
          onSubmit={() => reason.trim().length >= 3 && reject.mutate()}>
          <label>Reason (the Owner sees this)
            <textarea rows={2} required minLength={3} maxLength={1000} value={reason} onChange={(e) => setReason(e.target.value)} /></label>
          <ErrorText error={reject.error} />
        </Modal>
      )}
    </div>
  );
}
