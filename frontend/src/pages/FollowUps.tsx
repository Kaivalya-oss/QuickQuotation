import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api, type Page } from "../api/client";
import type { FollowUp, Lead } from "../api/types";
import { titleCase, when } from "../components/format";
import { AssigneeSelect, useMembers } from "../components/people";
import { Empty, ErrorText, Modal, PageHeader, Pager, Status, Unavailable, fromInputDateTime } from "../components/ui";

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
            <thead><tr><th>When</th><th>Type</th><th>Customer</th><th>Assigned to</th><th>Status</th><th /></tr></thead>
            <tbody>{list.data.items.map((f) => {
              const canAct = f.status === "SCHEDULED" && (manager || f.assigned_to === me);
              return (
                <tr key={f.id}>
                  <td>{when(f.scheduled_at)}</td><td>{titleCase(f.type)}</td>
                  <td><Link to={`/follow-ups/${f.id}`}>{f.customer?.name ?? "Open"}</Link></td><td>{nameOf(f.assigned_to)}</td>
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

type Action = "complete" | "cancel" | "reschedule" | "missed";

/** One follow-up, at the address its notifications link to. Works even when its lead belongs to someone else. */
export function FollowUpDetail() {
  const { id } = useParams();
  const qc = useQueryClient();
  const { nameOf, manager, me } = useMembers();
  const [action, setAction] = useState<Action | null>(null);
  const fu = useQuery({ queryKey: ["follow-up", id], queryFn: () => api<FollowUp>(`/api/v1/follow-ups/${id}`) });
  // Only for the link: a Salesperson given a follow-up on someone else's lead can't open the lead.
  const lead = useQuery({ queryKey: ["lead", fu.data?.lead_id], enabled: !!fu.data, retry: false,
    queryFn: () => api<Lead>(`/api/v1/leads/${fu.data!.lead_id}`) });
  if (!fu.data) return fu.isLoading ? <p className="muted">Loading…</p>
    : <Unavailable error={fu.error} what="follow-up" back="/follow-ups" backLabel="Go to follow-ups" />;
  const f = fu.data;
  const canAct = f.status === "SCHEDULED" && (manager || f.assigned_to === me);
  const c = f.customer;
  return (
    <div className="stack">
      <PageHeader title={`${titleCase(f.type)}${c ? ` with ${c.name}` : ""}`}>
        {f.overdue ? <Status value="MISSED" /> : <Status value={f.status} />}
        {canAct && <>
          <button onClick={() => setAction("complete")}>Done</button>
          <button onClick={() => setAction("reschedule")}>Reschedule</button>
          {f.overdue && <button onClick={() => setAction("missed")}>Missed</button>}
          <button onClick={() => setAction("cancel")}>Cancel</button>
        </>}
      </PageHeader>
      <section className="card">
        <dl className="facts">
          <dt>When</dt><dd>{when(f.scheduled_at)}{f.overdue && <span className="small warn-text"> overdue</span>}</dd>
          {c && <><dt>Customer</dt><dd>{lead.data ? <Link to={`/leads/${f.lead_id}`}>{c.name}</Link> : c.name} · {c.phone}</dd></>}
          <dt>Assigned to</dt><dd>{nameOf(f.assigned_to)}</dd>
          {f.notes && <><dt>Notes</dt><dd>{f.notes}</dd></>}
          {f.outcome && <><dt>Outcome</dt><dd>{f.outcome}</dd></>}
          {f.next_action && <><dt>Next action</dt><dd>{f.next_action}</dd></>}
          {f.completed_at && <><dt>Done</dt><dd>{when(f.completed_at)}</dd></>}
          {f.closed_reason && <><dt>Reason</dt><dd>{f.closed_reason}</dd></>}
          {f.rescheduled_to && <><dt>Moved to</dt><dd><Link to={`/follow-ups/${f.rescheduled_to}`}>the new follow-up</Link></dd></>}
        </dl>
      </section>
      <Link to="/follow-ups">← All follow-ups</Link>
      {action && <ActionDialog f={f} action={action} onClose={() => setAction(null)}
        onDone={() => ["follow-up", "follow-ups", "lead"].forEach((k) => qc.invalidateQueries({ queryKey: [k] }))} />}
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
