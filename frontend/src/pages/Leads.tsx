import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { api, type Page } from "../api/client";
import type { Activity, Customer, FollowUp, Lead, LeadStatus, Quotation, TestRide, Urgency, Variant } from "../api/types";
import { day, titleCase, when } from "../components/format";
import { AssigneeSelect, useMembers } from "../components/people";
import { Empty, ErrorText, Modal, PageHeader, Pager, Status } from "../components/ui";
import { useCustomerSearch } from "./Customers";
import { FollowUpForm } from "./FollowUps";
import { TestRideForm } from "./TestRides";
import { SOURCE_LIST, SourceSuggestions } from "../components/source";
import { URGENCIES, URGENCY, UrgencyBadge, UrgencySelect } from "../components/urgency";
import { useVariants, vehicleName } from "./Vehicles";

// Approved rules: forward only (skipping allowed), any open lead can be lost; BOOKED and LOST are final.
const PIPELINE: LeadStatus[] = ["NEW", "CONTACTED", "TEST_RIDE", "BOOKED"];
export const nextStatuses = (s: LeadStatus): LeadStatus[] =>
  s === "BOOKED" || s === "LOST" ? [] : [...PIPELINE.slice(PIPELINE.indexOf(s) + 1), "LOST"];

export function Leads() {
  const navigate = useNavigate();
  const { nameOf, manager } = useMembers();
  const [params] = useSearchParams();
  const alert = params.get("alert"); // from "N leads have been ignored": show those leads only
  const [status, setStatus] = useState("");
  const [urgency, setUrgency] = useState("");
  const [search, setSearch] = useState("");
  const [unassigned, setUnassigned] = useState(params.get("unassigned") === "true");
  const [page, setPage] = useState(1);
  const [creating, setCreating] = useState(false);
  const list = useQuery({
    queryKey: ["leads", status, urgency, search, unassigned, alert, page],
    queryFn: () => api<Page<Lead>>(`/api/v1/leads?page=${page}&page_size=20${status ? `&status=${status}` : ""}` +
      `${urgency ? `&urgency=${urgency}` : ""}${unassigned ? "&unassigned=true" : ""}${alert ? `&alert=${encodeURIComponent(alert)}` : ""}&search=${encodeURIComponent(search)}`),
  });
  return (
    <div className="stack">
      <PageHeader title="Leads"><button className="primary" onClick={() => setCreating(true)}>New lead</button></PageHeader>
      {alert && <p className="notice">Only the leads from your alert, as they are now.{" "}
        <Link to="/leads" onClick={() => setPage(1)}>Show all leads</Link></p>}
      <section className="card">
        <div className="toolbar">
          <input type="search" placeholder="Search customer, phone or notes" value={search}
            onChange={(e) => { setSearch(e.target.value); setPage(1); }} aria-label="Search leads" />
          <select value={status} onChange={(e) => { setStatus(e.target.value); setPage(1); }} aria-label="Status">
            <option value="">All statuses</option>
            {[...PIPELINE, "LOST"].map((s) => <option key={s} value={s}>{titleCase(s)}</option>)}
          </select>
          <select value={urgency} onChange={(e) => { setUrgency(e.target.value); setPage(1); }} aria-label="Urgency">
            <option value="">Hot, warm and cold</option>
            {URGENCIES.map((u) => <option key={u} value={u}>{URGENCY[u].label}: {URGENCY[u].meaning}</option>)}
          </select>
          {manager && <label className="check"><input type="checkbox" checked={unassigned}
            onChange={(e) => { setUnassigned(e.target.checked); setPage(1); }} /> Unassigned only</label>}
        </div>
        {list.data?.items.length ? (
          <table>
            <thead><tr><th>Customer</th><th>Urgency</th><th>Status</th><th>Source</th><th>Assigned to</th><th>Last activity</th></tr></thead>
            <tbody>{list.data.items.map((l) => (
              <tr key={l.id} className="clickable" onClick={() => navigate(`/leads/${l.id}`)}>
                <td>{l.customer.name}{l.customer.phone && <span className="muted small"> · {l.customer.phone}</span>}</td>
                <td><UrgencyBadge value={l.urgency} /></td>
                <td><Status value={l.status} /></td><td>{l.source ?? "—"}</td><td>{nameOf(l.assigned_to)}</td>
                <td>{when(l.last_activity_at)}</td>
              </tr>
            ))}</tbody>
          </table>
        ) : <Empty>{list.isLoading ? "Loading…" : "No leads."}</Empty>}
        <ErrorText error={list.error} />
        {list.data && <Pager page={page} pages={list.data.pages} onPage={setPage} />}
      </section>
      {creating && <LeadForm onClose={() => setCreating(false)} onSaved={(l) => navigate(`/leads/${l.id}`)} />}
    </div>
  );
}

function LeadForm({ onClose, onSaved }: { onClose: () => void; onSaved: (l: Lead) => void }) {
  const qc = useQueryClient();
  const [search, setSearch] = useState("");
  const customers = useCustomerSearch(search);
  const variants = useVariants();
  const [customer, setCustomer] = useState<Customer | null>(null);
  const [d, setD] = useState({ assigned_to: "", source: "", interested_variant_id: "", notes: "", urgency: "" as Urgency | "" });
  const save = useMutation({
    mutationFn: () => api<Lead>("/api/v1/leads", { body: { customer_id: customer!.id, assigned_to: d.assigned_to || null,
      urgency: d.urgency || null, source: d.source || null, interested_variant_id: d.interested_variant_id || null, notes: d.notes || null } }),
    onSuccess: (l) => { qc.invalidateQueries({ queryKey: ["leads"] }); onSaved(l); onClose(); },
  });
  return (
    <Modal open title="New lead" onClose={onClose} busy={save.isPending} onSubmit={() => customer && save.mutate()}>
      {customer ? <p>{customer.name} · {customer.phone} <button type="button" className="link" onClick={() => setCustomer(null)}>Change</button></p> : (
        <label>Customer
          <input type="search" placeholder="Search customers" value={search} onChange={(e) => setSearch(e.target.value)} />
          <ul className="choice-list">{customers.data?.items.slice(0, 5).map((c) => (
            <li key={c.id}><button type="button" onClick={() => setCustomer(c)}><strong>{c.name}</strong>
              <span className="muted">{c.phone}</span></button></li>))}</ul>
        </label>
      )}
      <AssigneeSelect value={d.assigned_to} onChange={(v) => setD({ ...d, assigned_to: v })} allowNone />
      <div className="grid-2">
        <label>Source<input value={d.source} maxLength={60} list={SOURCE_LIST} placeholder="Walk-in, phone call…"
          onChange={(e) => setD({ ...d, source: e.target.value })} /><SourceSuggestions /></label>
        <label>Interested in
          <select value={d.interested_variant_id} onChange={(e) => setD({ ...d, interested_variant_id: e.target.value })}>
            <option value="">—</option>
            {variants.data?.items.map((v) => <option key={v.id} value={v.id}>{vehicleName(v)}</option>)}
          </select>
        </label>
      </div>
      <UrgencySelect value={d.urgency} onChange={(urgency) => setD({ ...d, urgency })} />
      <label>Notes<textarea rows={2} value={d.notes} onChange={(e) => setD({ ...d, notes: e.target.value })} /></label>
      {!customer && <p className="muted small">Choose a customer to continue.</p>}
      <ErrorText error={save.error} />
    </Modal>
  );
}

export function LeadDetail() {
  const { id } = useParams();
  const qc = useQueryClient();
  const { nameOf, manager, me } = useMembers();
  const [dialog, setDialog] = useState<"edit" | "status" | "assign" | "follow-up" | "ride" | "quote" | null>(null);
  const lead = useQuery({ queryKey: ["lead", id], queryFn: () => api<Lead>(`/api/v1/leads/${id}`) });
  const interested = useVehicle(lead.data?.interested_variant_id);
  const activity = useQuery({ queryKey: ["lead", id, "activity"], queryFn: () => api<Activity[]>(`/api/v1/leads/${id}/activity`) });
  const followUps = useQuery({ queryKey: ["follow-ups", "lead", id],
    queryFn: () => api<Page<FollowUp>>(`/api/v1/follow-ups?lead_id=${id}&page_size=50`) });
  const rides = useQuery({ queryKey: ["test-rides", "lead", id],
    queryFn: () => api<Page<TestRide>>(`/api/v1/test-rides?lead_id=${id}&page_size=50`) });
  const refresh = () => { ["lead", "leads", "follow-ups", "test-rides"].forEach((k) => qc.invalidateQueries({ queryKey: [k] })); };

  if (!lead.data) return lead.isLoading ? <p className="muted">Loading…</p> : <ErrorText error={lead.error} />;
  const l = lead.data;
  const open = !["BOOKED", "LOST"].includes(l.status);
  const canWork = manager || l.assigned_to === me;
  return (
    <div className="stack">
      <PageHeader title={l.customer.name}>
        <Status value={l.status} />
        {canWork && open && <button onClick={() => setDialog("edit")}>Edit</button>}
        {canWork && open && <button onClick={() => setDialog("status")}>Change status</button>}
        {manager && open && <button onClick={() => setDialog("assign")}>Assign</button>}
        {canWork && open && <button onClick={() => setDialog("follow-up")}>Schedule follow-up</button>}
        {canWork && open && <button onClick={() => setDialog("ride")}>Book test ride</button>}
        {canWork && open && <Link className="button" to={`/quotations/new?lead=${l.id}&customer=${l.customer.id}`}>New quotation</Link>}
        {canWork && <button onClick={() => setDialog("quote")}>Link quotation</button>}
      </PageHeader>
      <section className="card">
        <dl className="facts">
          <dt>Phone</dt><dd>{l.customer.phone || "—"}</dd><dt>Assigned to</dt><dd>{nameOf(l.assigned_to)}</dd>
          <dt>Urgency</dt><dd>{l.urgency ? <><UrgencyBadge value={l.urgency} /> <span className="muted small">{URGENCY[l.urgency].meaning}</span></> : "—"}</dd>
          <dt>Source</dt><dd>{l.source ?? "—"}</dd>
          <dt>Interested in</dt><dd>{!l.interested_variant_id ? "—" : interested.data ? vehicleName(interested.data) : interested.isError ? "A vehicle no longer listed" : "…"}</dd>
          <dt>Created</dt><dd>{when(l.created_at)}</dd>
          {l.lost_reason && <><dt>Lost because</dt><dd>{l.lost_reason}</dd></>}
          {l.notes && <><dt>Notes</dt><dd>{l.notes}</dd></>}
          {l.quotation_ids.length > 0 && <><dt>Quotations</dt><dd>{l.quotation_ids.map((q, i) =>
            <Link key={q} to={`/quotations/${q}`}>{i ? ", " : ""}open #{i + 1}</Link>)}</dd></>}
        </dl>
      </section>
      <div className="two-col">
        <section className="card">
          <h2>Follow-ups</h2>
          {followUps.data?.items.length ? (
            <ul className="timeline">{followUps.data.items.map((f) => (
              <li key={f.id}><Status value={f.overdue ? "MISSED" : f.status} /> {titleCase(f.type)} · {when(f.scheduled_at)}
                {f.outcome && <div className="small muted">{f.outcome}</div>}</li>
            ))}</ul>
          ) : <Empty>None yet.</Empty>}
          <h2>Test rides</h2>
          {rides.data?.items.length ? (
            <ul className="timeline">{rides.data.items.map((t) => (
              <li key={t.id}><Status value={t.status} /> {when(t.scheduled_at)}{t.outcome && <div className="small muted">{t.outcome}</div>}</li>
            ))}</ul>
          ) : <Empty>None yet.</Empty>}
        </section>
        <section className="card">
          <h2>History</h2>
          <ul className="timeline">{activity.data?.map((a) => (
            <li key={a.id}><strong>{titleCase(a.action)}</strong> <span className="muted small">· {when(a.at)} · {nameOf(a.actor) ?? "System"}</span>
              {a.details && <div className="small muted">{describe(a.details, nameOf)}</div>}</li>
          ))}</ul>
        </section>
      </div>
      {dialog === "edit" && <EditLeadDialog lead={l} onClose={() => setDialog(null)} onDone={refresh} />}
      {dialog === "status" && <StatusDialog lead={l} onClose={() => setDialog(null)} onDone={refresh} />}
      {dialog === "assign" && <AssignDialog lead={l} onClose={() => setDialog(null)} onDone={refresh} />}
      {dialog === "follow-up" && <FollowUpForm leadId={l.id} onClose={() => setDialog(null)} onDone={refresh} />}
      {dialog === "ride" && <TestRideForm customerId={l.customer.id} leadId={l.id} onClose={() => setDialog(null)} onDone={refresh} />}
      {dialog === "quote" && <LinkQuoteDialog lead={l} onClose={() => setDialog(null)} onDone={refresh} />}
    </div>
  );
}

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const PERSON_KEYS = new Set(["assigned_to", "from", "to"]);

/** History details in words: staff ids become names, statuses read naturally, other ids are left out. */
function describe(d: Record<string, unknown>, nameOf: (id: string | null) => string) {
  return Object.entries(d).filter(([, v]) => v !== null && v !== undefined).map(([k, v]) => {
    let text: string;
    if (typeof v === "string" && UUID.test(v)) {
      if (!PERSON_KEYS.has(k)) return null;
      text = nameOf(v);
    } else if (typeof v === "object") {
      const o = v as { old?: unknown; new?: unknown };
      text = "old" in o || "new" in o ? `${o.old ?? "—"} → ${o.new ?? "—"}` : JSON.stringify(v);
    } else if (typeof v === "string" && /^\d{4}-\d{2}-\d{2}T/.test(v)) {
      text = when(v);
    } else {
      text = typeof v === "string" && /^[A-Z_]+$/.test(v) ? titleCase(v) : String(v);
    }
    return `${titleCase(k)}: ${text}`;
  }).filter(Boolean).join(" · ");
}

/** One vehicle by id, for a lead's interest (the vehicle list loads only the first 50). */
function useVehicle(id: string | null | undefined) {
  return useQuery({ queryKey: ["vehicle", id], enabled: !!id, retry: false,
    queryFn: () => api<Variant>(`/api/v1/vehicles/${id}`) });
}

/** Urgency, source, interested vehicle and notes: the details a typing slip can get wrong. */
function EditLeadDialog({ lead, onClose, onDone }: { lead: Lead; onClose: () => void; onDone: () => void }) {
  const variants = useVariants();
  const [d, setD] = useState({ source: lead.source ?? "", interested_variant_id: lead.interested_variant_id ?? "",
    notes: lead.notes ?? "", urgency: (lead.urgency ?? "") as Urgency | "" });
  const current = useVehicle(lead.interested_variant_id);
  const listed = variants.data?.items.some((v) => v.id === lead.interested_variant_id);
  const save = useMutation({
    mutationFn: () => api(`/api/v1/leads/${lead.id}`, { method: "PUT", headers: { "If-Match": `"${lead.version}"` },
      body: { urgency: d.urgency || null, source: d.source.trim() || null, interested_variant_id: d.interested_variant_id || null,
        notes: d.notes.trim() || null } }),
    onSuccess: () => { onDone(); onClose(); },
  });
  return (
    <Modal open title="Edit lead" onClose={onClose} busy={save.isPending} onSubmit={() => save.mutate()}>
      <UrgencySelect value={d.urgency} onChange={(urgency) => setD({ ...d, urgency })} />
      <label>Source<input value={d.source} maxLength={60} list={SOURCE_LIST} placeholder="Walk-in, phone call, website…"
        onChange={(e) => setD({ ...d, source: e.target.value })} /><SourceSuggestions /></label>
      <label>Interested in
        <select value={d.interested_variant_id} onChange={(e) => setD({ ...d, interested_variant_id: e.target.value })}>
          <option value="">Not decided</option>
          {lead.interested_variant_id && variants.data && !listed &&
            <option value={lead.interested_variant_id}>{current.data ? vehicleName(current.data) : "A vehicle no longer listed"}</option>}
          {variants.data?.items.map((v) => <option key={v.id} value={v.id}>{vehicleName(v)}</option>)}
        </select>
      </label>
      <label>Notes<textarea value={d.notes} maxLength={4000} onChange={(e) => setD({ ...d, notes: e.target.value })} /></label>
      <ErrorText error={save.error} />
    </Modal>
  );
}

function StatusDialog({ lead, onClose, onDone }: { lead: Lead; onClose: () => void; onDone: () => void }) {
  const options = nextStatuses(lead.status);
  const [to, setTo] = useState<LeadStatus>(options[0]);
  const [reason, setReason] = useState("");
  const save = useMutation({
    mutationFn: () => api(`/api/v1/leads/${lead.id}/status`, { method: "PUT", headers: { "If-Match": `"${lead.version}"` },
      body: { to_status: to, from_status: lead.status, reason: reason || null } }),
    onSuccess: () => { onDone(); onClose(); },
  });
  return (
    <Modal open title="Change status" onClose={onClose} busy={save.isPending} onSubmit={() => save.mutate()}>
      <label>New status<select value={to} onChange={(e) => setTo(e.target.value as LeadStatus)}>
        {options.map((s) => <option key={s} value={s}>{titleCase(s)}</option>)}</select></label>
      {to === "LOST" && <label>Why was it lost?<input value={reason} onChange={(e) => setReason(e.target.value)} /></label>}
      {(to === "BOOKED" || to === "LOST") && <p className="muted small">This closes the lead; it can't be reopened.</p>}
      <ErrorText error={save.error} />
    </Modal>
  );
}

function AssignDialog({ lead, onClose, onDone }: { lead: Lead; onClose: () => void; onDone: () => void }) {
  const [to, setTo] = useState(lead.assigned_to ?? "");
  const save = useMutation({
    mutationFn: () => api(`/api/v1/leads/${lead.id}/assign`, { method: "PUT",
      headers: { "If-Match": `"${lead.version}"` }, body: { assigned_to: to || null } }),
    onSuccess: () => { onDone(); onClose(); },
  });
  return (
    <Modal open title="Assign lead" onClose={onClose} busy={save.isPending} onSubmit={() => save.mutate()}>
      <AssigneeSelect value={to} onChange={setTo} allowNone />
      <p className="muted small">Its open follow-ups and test rides move with it.</p>
      <ErrorText error={save.error} />
    </Modal>
  );
}

function LinkQuoteDialog({ lead, onClose, onDone }: { lead: Lead; onClose: () => void; onDone: () => void }) {
  const quotes = useQuery({ queryKey: ["quotations", "customer", lead.customer.id],
    queryFn: () => api<Page<Quotation>>(`/api/v1/quotations?customer_id=${lead.customer.id}&page_size=50`) });
  const [qid, setQid] = useState("");
  const save = useMutation({
    mutationFn: () => api(`/api/v1/leads/${lead.id}/quotations`, { body: { quotation_id: qid } }),
    onSuccess: () => { onDone(); onClose(); },
  });
  const choices = quotes.data?.items.filter((q) => !lead.quotation_ids.includes(q.id)) ?? [];
  return (
    <Modal open title="Link a quotation" onClose={onClose} busy={save.isPending} onSubmit={() => qid && save.mutate()}>
      {choices.length ? (
        <label>Quotation<select value={qid} onChange={(e) => setQid(e.target.value)} required>
          <option value="">Choose…</option>
          {choices.map((q) => <option key={q.id} value={q.id}>{q.number} · {q.primary.vehicle} · {day(q.created_at)}</option>)}
        </select></label>
      ) : <p className="muted">This customer has no other quotations you can link.</p>}
      <ErrorText error={save.error} />
    </Modal>
  );
}
