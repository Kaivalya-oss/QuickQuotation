import { useMutation } from "@tanstack/react-query";
import { useState } from "react";
import { day, when } from "../../components/format";
import { ErrorText, Modal } from "../../components/ui";
import { A, api, type ShowroomSummary } from "../api";

const WAITS = [[90, "90 days (recommended)"], [30, "30 days"], [7, "7 days (if the Owner asked for it sooner)"]] as const;

/** Closing a showroom that has left, and what happens to its data until it's gone. */
export function CloseShowroom({ s, onChange }: { s: ShowroomSummary; onChange: () => void }) {
  const [open, setOpen] = useState(false);
  const keepsOwn = s.provisioning?.held_by === "CUSTOMER";
  const [reason, setReason] = useState("");
  const [name, setName] = useState("");
  const [days, setDays] = useState(90);
  const close = useMutation({
    mutationFn: () => api<{ owners: number; owners_told: number }>(`${A}/showrooms/${s.id}/close`, {
      body: { reason: reason.trim(), confirm_name: name.trim(), delete_after_days: days } }),
    onSuccess: () => { setOpen(false); setReason(""); setName(""); onChange(); },
  });
  const reopen = useMutation({
    mutationFn: () => api(`${A}/showrooms/${s.id}/reopen`, { method: "POST" }),
    onSuccess: () => { close.reset(); onChange(); },
  });

  if (s.deleted_at) {
    return (
      <section className="card">
        <h2>Data deleted</h2>
        <p>This showroom's data was permanently deleted on {when(s.deleted_at)}.{keepsOwn && " Its own database was not touched."} Its name, legal details and payments are
          kept for your own records.</p>
      </section>
    );
  }
  if (s.status === "CLOSED") {
    const started = s.provisioning?.state === "DELETING";
    const untold = close.data ? close.data.owners - close.data.owners_told : 0;
    return (
      <section className="card stack">
        <h2>Closed</h2>
        <p>{started ? "Its data is being deleted now." : <>Its data will be permanently deleted on <strong>{day(s.delete_after)}</strong>.</>}
          {keepsOwn && " The customer's own database is never touched."}</p>
        <dl className="facts">
          <dt>Closed</dt><dd>{when(s.closed_at)}</dd>
          <dt>Reason</dt><dd>{s.closed_reason}</dd>
        </dl>
        {started && s.provisioning?.last_error_code && (
          <p className="warn-text">The last try failed ({s.provisioning.last_error_code}). It's tried again every 10 minutes.</p>
        )}
        {untold > 0 && <p className="warn-text">The email to {untold === 1 ? "an Owner" : `${untold} Owners`} couldn't be sent. Please tell them yourself.</p>}
        {!started && (
          <div className="actions">
            <button className="primary" onClick={() => reopen.mutate()} disabled={reopen.isPending}>Reopen showroom</button>
          </div>
        )}
        <ErrorText error={reopen.error} />
      </section>
    );
  }
  return (
    <section className="card stack">
      <h2>Close this showroom</h2>
      <p className="muted">For a showroom that has left. Everyone is locked out, and its data is deleted after a waiting time.
        To lock it only for now, use Suspend.</p>
      <div className="actions"><button className="danger" onClick={() => setOpen(true)}>Close showroom…</button></div>
      <Modal danger title={`Close ${s.name}?`} open={open} onClose={() => setOpen(false)} submitLabel="Close showroom"
        busy={close.isPending} disabled={name.trim() !== s.name.trim()} onSubmit={() => close.mutate()}>
        <p>Its staff lose access straight away, and the Owner is emailed the deletion date. You can reopen it until then.
          {keepsOwn ? " After that, its stored PDFs, logo and staff accounts are gone for good. Its records stay in the customer's own database."
            : " After that, its customers, leads, quotations, files and staff accounts are gone for good."}</p>
        <label>Delete the data after
          <select value={days} onChange={(e) => setDays(Number(e.target.value))}>
            {WAITS.map(([n, label]) => <option key={n} value={n}>{label}</option>)}
          </select>
        </label>
        <label>Reason (recorded in the activity log)
          <textarea value={reason} onChange={(e) => setReason(e.target.value)} required minLength={3} maxLength={500} />
        </label>
        <label><span>Type <strong>{s.name}</strong> to confirm</span>
          <input value={name} onChange={(e) => setName(e.target.value)} autoComplete="off" required />
        </label>
        <ErrorText error={close.error} />
      </Modal>
    </section>
  );
}
