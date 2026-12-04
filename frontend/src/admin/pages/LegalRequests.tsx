import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";
import { when } from "../../components/format";
import { Empty, ErrorText, Modal, PageHeader, Status } from "../../components/ui";
import { A, LEGAL_FIELDS, api, type LegalIdentity } from "../api";

interface Request {
  id: string;
  tenant_id: string;
  showroom: string;
  proposed: Partial<LegalIdentity>;
  reason: string | null;
  status: string;
  decided_reason: string | null;
  created_at: string;
  decided_at: string | null;
}

const STATUSES = ["PENDING", "APPROVED", "REJECTED", "WITHDRAWN"];

export function LegalRequests() {
  const [status, setStatus] = useState("PENDING");
  const [open, setOpen] = useState<Request | null>(null);
  const q = useQuery({
    queryKey: ["legal-requests", status],
    queryFn: () => api<Request[]>(`${A}/legal-identity-requests?status=${status}`),
  });

  return (
    <div className="stack">
      <PageHeader title="Legal identity requests" />
      <section className="card">
        <p className="muted small">Owners ask here to change the legal details printed on their quotations. Nothing
          changes until you approve.</p>
        <div className="tabs" role="tablist">
          {STATUSES.map((s) => (
            <button key={s} type="button" role="tab" aria-selected={status === s} className={status === s ? "on" : ""}
              onClick={() => setStatus(s)}>{s.charAt(0) + s.slice(1).toLowerCase()}</button>
          ))}
        </div>
        <ErrorText error={q.error} />
        {q.data && (q.data.length === 0 ? <Empty>No {status.toLowerCase()} requests.</Empty> : (
          <table>
            <thead><tr><th>Showroom</th><th>Asked</th><th>Owner's reason</th><th>Status</th><th /></tr></thead>
            <tbody>
              {q.data.map((r) => (
                <tr key={r.id}>
                  <td><Link to={`/showrooms/${r.tenant_id}`}>{r.showroom}</Link></td>
                  <td className="small">{when(r.created_at)}</td>
                  <td className="small">{r.reason ?? "—"}</td>
                  <td><Status value={r.status} />{r.decided_reason && <div className="muted small">{r.decided_reason}</div>}</td>
                  <td><button onClick={() => setOpen(r)}>{r.status === "PENDING" ? "Review" : "View"}</button></td>
                </tr>
              ))}
            </tbody>
          </table>
        ))}
      </section>
      {open && <Review request={open} onClose={() => setOpen(null)} />}
    </div>
  );
}

function Review({ request, onClose }: { request: Request; onClose: () => void }) {
  const qc = useQueryClient();
  const current = useQuery({
    queryKey: ["legal", request.tenant_id],
    queryFn: () => api<LegalIdentity | null>(`${A}/showrooms/${request.tenant_id}/legal-identity`),
  });
  const [note, setNote] = useState("");
  const [rejecting, setRejecting] = useState(false);
  const done = () => {
    qc.invalidateQueries({ queryKey: ["legal-requests"] });
    qc.invalidateQueries({ queryKey: ["legal", request.tenant_id] });
    qc.invalidateQueries({ queryKey: ["activity"] });
    onClose();
  };
  const approve = useMutation({
    mutationFn: () => api(`${A}/legal-identity-requests/${request.id}/approve`, { body: { reason: note.trim() || null } }),
    onSuccess: done,
  });
  const reject = useMutation({
    mutationFn: () => api(`${A}/legal-identity-requests/${request.id}/reject`, { body: { reason: note.trim() } }),
    onSuccess: done,
  });
  const pending = request.status === "PENDING";
  const now = current.data;

  return (
    <Modal title={`${request.showroom}: legal identity`} open onClose={onClose} wide>
      <div className="stack">
        {request.reason && <p><span className="muted">Owner's reason:</span> {request.reason}</p>}
        <ErrorText error={current.error} />
        <table>
          <thead><tr><th>Field</th><th>Now</th><th>{pending ? "Proposed" : "Requested"}</th></tr></thead>
          <tbody>
            {LEGAL_FIELDS.map((f) => {
              const before = (now?.[f.key] as string | null | undefined) ?? "";
              const after = (request.proposed[f.key] as string | null | undefined) ?? "";
              const changed = before !== after;
              return (
                <tr key={f.key} className={changed ? "changed" : ""}>
                  <td>{f.label}</td>
                  <td className={changed ? "muted" : ""}>{before || "—"}</td>
                  <td>{changed ? <strong>{after || "(removed)"}</strong> : <span className="muted">{after || "—"}</span>}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
        {pending && (
          <>
            <label>
              {rejecting ? "Reason for rejecting (the Owner sees this)" : "Note for the Owner (optional)"}
              <textarea value={note} onChange={(e) => setNote(e.target.value)} maxLength={1000} />
            </label>
            <ErrorText error={approve.error || reject.error} />
            <div className="actions">
              {rejecting ? (
                <>
                  <button type="button" onClick={() => setRejecting(false)}>Back</button>
                  <button type="button" className="danger" disabled={note.trim().length < 3 || reject.isPending}
                    onClick={() => reject.mutate()}>Reject request</button>
                </>
              ) : (
                <>
                  <button type="button" onClick={() => setRejecting(true)}>Reject…</button>
                  <button type="button" className="primary" disabled={approve.isPending || current.isLoading}
                    onClick={() => approve.mutate()}>Approve and apply</button>
                </>
              )}
            </div>
          </>
        )}
      </div>
    </Modal>
  );
}
