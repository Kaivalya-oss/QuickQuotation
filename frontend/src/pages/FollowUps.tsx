import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";
import { api, type Page } from "../api/client";
import type { FollowUp } from "../api/types";
import { titleCase, when } from "../components/format";
import { AssigneeSelect, useMembers } from "../components/people";
import { Empty, ErrorText, Modal, PageHeader, Pager, Status, fromInputDateTime } from "../components/ui";

const TYPES = ["CALL", "VISIT", "WHATSAPP", "EMAIL"] as const;

export function FollowUps() {
  const qc = useQueryClient();
  const { nameOf, manager, me } = useMembers();
  const [due, setDue] = useState("today");
  const [page, setPage] = useState(1);
  const [acting, setActing] = useState<{ f: FollowUp; action: "complete" | "cancel" | "reschedule" | "missed" } | null>(null);
  const list = useQuery({
    queryKey: ["follow-ups", due, page],
    queryFn: () => api<Page<FollowUp>>(`/api/v1/follow-ups?page=${page}&page_size=20${due ? `&due=${due}` : ""}`),
  });
  return (
    <div className="stack">
      <PageHeader title="Follow-ups" />
      <section className="card">
        <div className="toolbar">
          <select value={due} onChange={(e) => { setDue(e.target.value); setPage(1); }} aria-label="Show">
            <option value="today">Due today</option><option value="overdue">Overdue</option>
            <option value="upcoming">Upcoming</option><option value="">All</option>
          </select>
          <span className="muted small">Schedule follow-ups from a lead.</span>
        </div>
        {list.data?.items.length ? (
          <table>
            <thead><tr><th>When</th><th>Type</th><th>Lead</th><th>Assigned to</th><th>Status</th><th /></tr></thead>
            <tbody>{list.data.items.map((f) => {
              const canAct = f.status === "SCHEDULED" && (manager || f.assigned_to === me);
              return (
                <tr key={f.id}>
                  <td>{when(f.scheduled_at)}</td><td>{titleCase(f.type)}</td>
                  <td><Link to={`/leads/${f.lead_id}`}>Open lead</Link></td><td>{nameOf(f.assigned_to)}</td>
                  <td>{f.overdue ? <Status value="MISSED" /> : <Status value={f.status} />}{f.overdue && <span className="small warn-text"> overdue</span>}</td>
                  <td className="actions">{canAct && <>
                    <button className="link" onClick={() => setActing({ f, action: "complete" })}>Done</button>
                    <button className="link" onClick={() => setActing({ f, action: "reschedule" })}>Reschedule</button>
                    {f.overdue && <button className="link" onClick={() => setActing({ f, action: "missed" })}>Missed</button>}
                    <button className="link" onClick={() => setActing({ f, action: "cancel" })}>Cancel</button>
                  </>}</td>
                </tr>
              );
            })}</tbody>
          </table>
        ) : <Empty>{list.isLoading ? "Loading…" : "Nothing here."}</Empty>}
        {list.data && <Pager page={page} pages={list.data.pages} onPage={setPage} />}
      </section>
      {acting && <ActionDialog {...acting} onClose={() => setActing(null)}
        onDone={() => qc.invalidateQueries({ queryKey: ["follow-ups"] })} />}
    </div>
  );
}

function ActionDialog({ f, action, onClose, onDone }: {
  f: FollowUp; action: "complete" | "cancel" | "reschedule" | "missed"; onClose: () => void; onDone: () => void;
}) {
  const [outcome, setOutcome] = useState("");
  const [nextAction, setNextAction] = useState("");
  const [at, setAt] = useState("");
  const [reason, setReason] = useState("");
  const headers = { "If-Match": `"${f.version}"` };
  const save = useMutation({
    mutationFn: () => {
      const url = `/api/v1/follow-ups/${f.id}/${action}`;
      if (action === "complete") return api(url, { headers, body: { outcome, next_action: nextAction || null,
        next_follow_up: at ? { scheduled_at: fromInputDateTime(at), type: f.type } : null } });
      if (action === "reschedule") return api(url, { headers, body: { scheduled_at: fromInputDateTime(at), reason: reason || null } });
      return api(url, { headers, body: { reason: reason || null } });
    },
    onSuccess: () => { onDone(); onClose(); },
  });
  const titles = { complete: "Record outcome", cancel: "Cancel follow-up", reschedule: "Reschedule", missed: "Mark as missed" };
  return (
    <Modal open title={titles[action]} onClose={onClose} busy={save.isPending} onSubmit={() => save.mutate()}>
      {action === "complete" && <>
        <label>What happened?<textarea rows={2} value={outcome} onChange={(e) => setOutcome(e.target.value)} required /></label>
        <label>Next action<input value={nextAction} onChange={(e) => setNextAction(e.target.value)} /></label>
        <label>Schedule the next follow-up (optional)<input type="datetime-local" value={at} onChange={(e) => setAt(e.target.value)} /></label>
      </>}
      {action === "reschedule" && <>
        <label>New time<input type="datetime-local" value={at} onChange={(e) => setAt(e.target.value)} required /></label>
        <label>Reason<input value={reason} onChange={(e) => setReason(e.target.value)} /></label>
        <p className="muted small">The original follow-up is kept in the history.</p>
      </>}
      {(action === "cancel" || action === "missed") && <label>Reason<input value={reason} onChange={(e) => setReason(e.target.value)} /></label>}
      <ErrorText error={save.error} />
    </Modal>
  );
}

export function FollowUpForm({ leadId, onClose, onDone }: { leadId: string; onClose: () => void; onDone: () => void }) {
  const [d, setD] = useState({ type: "CALL", at: "", notes: "", assigned_to: "" });
  const save = useMutation({
    mutationFn: () => api("/api/v1/follow-ups", { body: { lead_id: leadId, type: d.type, scheduled_at: fromInputDateTime(d.at),
      notes: d.notes || null, assigned_to: d.assigned_to || null } }),
    onSuccess: () => { onDone(); onClose(); },
  });
  return (
    <Modal open title="Schedule a follow-up" onClose={onClose} busy={save.isPending} onSubmit={() => save.mutate()}>
      <div className="grid-2">
        <label>Type<select value={d.type} onChange={(e) => setD({ ...d, type: e.target.value })}>
          {TYPES.map((t) => <option key={t} value={t}>{titleCase(t)}</option>)}</select></label>
        <label>When<input type="datetime-local" value={d.at} onChange={(e) => setD({ ...d, at: e.target.value })} required /></label>
      </div>
      <AssigneeSelect value={d.assigned_to} onChange={(v) => setD({ ...d, assigned_to: v })} />
      <label>Notes<textarea rows={2} value={d.notes} onChange={(e) => setD({ ...d, notes: e.target.value })} /></label>
      <p className="muted small">This records a contact for staff to make; nothing is sent to the customer.</p>
      <ErrorText error={save.error} />
    </Modal>
  );
}
