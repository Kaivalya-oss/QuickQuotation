import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api, type Page } from "../api/client";
import type { Customer, Lead, TestRide } from "../api/types";
import { when } from "../components/format";
import { AssigneeSelect, useMembers } from "../components/people";
import { Empty, ErrorText, Modal, PageHeader, Pager, Status, Unavailable, fromInputDateTime } from "../components/ui";
import { useCustomerSearch } from "./Customers";
import { useVariants, vehicleName } from "./Vehicles";

export function TestRides() {
  const qc = useQueryClient();
  const { nameOf, manager, me } = useMembers();
  const variants = useVariants();
  const [status, setStatus] = useState("");
  const [date, setDate] = useState("");
  const [page, setPage] = useState(1);
  const [booking, setBooking] = useState(false);
  const [acting, setActing] = useState<{ t: TestRide; action: "confirm" | "complete" | "cancel" | "reschedule" } | null>(null);
  const list = useQuery({
    queryKey: ["test-rides", status, date, page],
    queryFn: () => api<Page<TestRide>>(`/api/v1/test-rides?page=${page}&page_size=20${status ? `&status=${status}` : ""}` +
      `${date ? `&date=${date}` : ""}`),
  });
  const vehicle = (id: string) => { const v = variants.data?.items.find((x) => x.id === id); return v ? vehicleName(v) : "—"; };
  return (
    <div className="stack">
      <PageHeader title="Test rides"><button className="primary" onClick={() => setBooking(true)}>Book test ride</button></PageHeader>
      <section className="card">
        <div className="toolbar">
          <input type="date" value={date} onChange={(e) => { setDate(e.target.value); setPage(1); }} aria-label="Day" />
          <select value={status} onChange={(e) => { setStatus(e.target.value); setPage(1); }} aria-label="Status">
            <option value="">All</option><option value="REQUESTED">Requested</option><option value="CONFIRMED">Confirmed</option>
            <option value="COMPLETED">Completed</option><option value="CANCELLED">Cancelled</option>
          </select>
        </div>
        {list.data?.items.length ? (
          <table>
            <thead><tr><th>When</th><th>Customer</th><th>Vehicle</th><th>Assigned to</th><th>Status</th><th /></tr></thead>
            <tbody>{list.data.items.map((t) => {
              const canAct = ["REQUESTED", "CONFIRMED"].includes(t.status) && (manager || t.assigned_to === me);
              return (
                <tr key={t.id}>
                  <td>{when(t.scheduled_at)}</td>
                  <td><Link to={`/test-rides/${t.id}`}>{t.customer?.name ?? "Open"}</Link></td><td>{vehicle(t.variant_id)}</td><td>{nameOf(t.assigned_to)}</td><td><Status value={t.status} /></td>
                  <td className="actions">{canAct && <>
                    {t.status === "REQUESTED" && <button className="link" onClick={() => setActing({ t, action: "confirm" })}>Confirm</button>}
                    <button className="link" onClick={() => setActing({ t, action: "complete" })}>Completed</button>
                    <button className="link" onClick={() => setActing({ t, action: "reschedule" })}>Reschedule</button>
                    <button className="link" onClick={() => setActing({ t, action: "cancel" })}>Cancel</button>
                  </>}</td>
                </tr>
              );
            })}</tbody>
          </table>
        ) : <Empty>{list.isLoading ? "Loading…" : "No test rides."}</Empty>}
        {list.data && <Pager page={page} pages={list.data.pages} onPage={setPage} />}
      </section>
      {booking && <TestRideForm onClose={() => setBooking(false)} onDone={() => qc.invalidateQueries({ queryKey: ["test-rides"] })} />}
      {acting && <RideAction {...acting} onClose={() => setActing(null)} onDone={() => qc.invalidateQueries({ queryKey: ["test-rides"] })} />}
    </div>
  );
}

type RideActionName = "confirm" | "complete" | "cancel" | "reschedule";

/** One test ride, at the address its notifications link to. */
export function TestRideDetail() {
  const { id } = useParams();
  const qc = useQueryClient();
  const { nameOf, manager, me } = useMembers();
  const variants = useVariants();
  const [action, setAction] = useState<RideActionName | null>(null);
  const ride = useQuery({ queryKey: ["test-ride", id], queryFn: () => api<TestRide>(`/api/v1/test-rides/${id}`) });
  const lead = useQuery({ queryKey: ["lead", ride.data?.lead_id], enabled: !!ride.data?.lead_id, retry: false,
    queryFn: () => api<Lead>(`/api/v1/leads/${ride.data!.lead_id}`) });
  if (!ride.data) return ride.isLoading ? <p className="muted">Loading…</p>
    : <Unavailable error={ride.error} what="test ride" back="/test-rides" backLabel="Go to test rides" />;
  const t = ride.data;
  const canAct = ["REQUESTED", "CONFIRMED"].includes(t.status) && (manager || t.assigned_to === me);
  const v = variants.data?.items.find((x) => x.id === t.variant_id);
  const c = t.customer;
  return (
    <div className="stack">
      <PageHeader title={`Test ride${c ? ` with ${c.name}` : ""}`}>
        <Status value={t.status} />
        {canAct && <>
          {t.status === "REQUESTED" && <button onClick={() => setAction("confirm")}>Confirm</button>}
          <button onClick={() => setAction("complete")}>Completed</button>
          <button onClick={() => setAction("reschedule")}>Reschedule</button>
          <button onClick={() => setAction("cancel")}>Cancel</button>
        </>}
      </PageHeader>
      <section className="card">
        <dl className="facts">
          <dt>When</dt><dd>{when(t.scheduled_at)}</dd>
          <dt>Vehicle</dt><dd>{v ? vehicleName(v) : "—"}</dd>
          {c && <><dt>Customer</dt><dd>{lead.data ? <Link to={`/leads/${t.lead_id}`}>{c.name}</Link> : c.name} · {c.phone}</dd></>}
          <dt>Assigned to</dt><dd>{nameOf(t.assigned_to)}</dd>
          {t.notes && <><dt>Notes</dt><dd>{t.notes}</dd></>}
          {t.outcome && <><dt>How it went</dt><dd>{t.outcome}</dd></>}
          {t.completed_at && <><dt>Completed</dt><dd>{when(t.completed_at)}</dd></>}
          {t.cancelled_reason && <><dt>Reason</dt><dd>{t.cancelled_reason}</dd></>}
        </dl>
      </section>
      <Link to="/test-rides">← All test rides</Link>
      {action && <RideAction t={t} action={action} onClose={() => setAction(null)}
        onDone={() => ["test-ride", "test-rides", "lead"].forEach((k) => qc.invalidateQueries({ queryKey: [k] }))} />}
    </div>
  );
}

function RideAction({ t, action, onClose, onDone }: {
  t: TestRide; action: "confirm" | "complete" | "cancel" | "reschedule"; onClose: () => void; onDone: () => void;
}) {
  const [text, setText] = useState("");
  const [at, setAt] = useState("");
  const save = useMutation({
    mutationFn: () => {
      const url = `/api/v1/test-rides/${t.id}/${action}`;
      const headers = { "If-Match": `"${t.version}"` };
      if (action === "complete") return api(url, { headers, body: { outcome: text } });
      if (action === "reschedule") return api(url, { headers, body: { scheduled_at: fromInputDateTime(at), reason: text || null } });
      if (action === "cancel") return api(url, { headers, body: { reason: text || null } });
      return api(url, { headers, body: { notes: text || null } });
    },
    onSuccess: () => { onDone(); onClose(); },
  });
  const titles = { confirm: "Confirm test ride", complete: "Record outcome", cancel: "Cancel test ride", reschedule: "Reschedule" };
  return (
    <Modal open title={titles[action]} onClose={onClose} busy={save.isPending} onSubmit={() => save.mutate()}>
      {action === "reschedule" && <label>New time<input type="datetime-local" value={at} onChange={(e) => setAt(e.target.value)} required /></label>}
      <label>{action === "complete" ? "How did it go?" : action === "confirm" ? "Notes" : "Reason"}
        <textarea rows={2} value={text} onChange={(e) => setText(e.target.value)} required={action === "complete"} /></label>
      <ErrorText error={save.error} />
    </Modal>
  );
}

export function TestRideForm({ customerId, leadId, onClose, onDone }: {
  customerId?: string; leadId?: string; onClose: () => void; onDone: () => void;
}) {
  const variants = useVariants();
  const [search, setSearch] = useState("");
  const customers = useCustomerSearch(search);
  const [customer, setCustomer] = useState<Customer | null>(null);
  const [d, setD] = useState({ variant_id: "", at: "", notes: "", assigned_to: "" });
  const save = useMutation({
    mutationFn: () => api("/api/v1/test-rides", { body: { customer_id: customerId ?? customer!.id, lead_id: leadId ?? null,
      variant_id: d.variant_id, scheduled_at: fromInputDateTime(d.at), notes: d.notes || null,
      assigned_to: d.assigned_to || null } }),
    onSuccess: () => { onDone(); onClose(); },
  });
  return (
    <Modal open title="Book a test ride" onClose={onClose} busy={save.isPending}
      onSubmit={() => (customerId || customer) && save.mutate()}>
      {!customerId && (customer
        ? <p>{customer.name} <button type="button" className="link" onClick={() => setCustomer(null)}>Change</button></p>
        : <label>Customer<input type="search" value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Search" />
            <ul className="choice-list">{customers.data?.items.slice(0, 5).map((c) => (
              <li key={c.id}><button type="button" onClick={() => setCustomer(c)}><strong>{c.name}</strong>
                <span className="muted">{c.phone}</span></button></li>))}</ul></label>)}
      <div className="grid-2">
        <label>Vehicle<select value={d.variant_id} onChange={(e) => setD({ ...d, variant_id: e.target.value })} required>
          <option value="">Choose…</option>{variants.data?.items.map((v) => <option key={v.id} value={v.id}>{vehicleName(v)}</option>)}
        </select></label>
        <label>When<input type="datetime-local" value={d.at} onChange={(e) => setD({ ...d, at: e.target.value })} required /></label>
      </div>
      <AssigneeSelect value={d.assigned_to} onChange={(v) => setD({ ...d, assigned_to: v })} />
      <label>Notes<textarea rows={2} value={d.notes} onChange={(e) => setD({ ...d, notes: e.target.value })} /></label>
      <ErrorText error={save.error} />
    </Modal>
  );
}
