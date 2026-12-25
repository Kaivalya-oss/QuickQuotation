import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";
import { api } from "../api/client";
import type { HistoryEvent, Message, Quotation, QuotationDocument, QuotationLead, QuotationOption, QuotationStatus } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { day, rupees, titleCase, when } from "../components/format";
import { Empty, ErrorText, Modal, PageHeader, Status, download, newKey, openPdf, printPdf } from "../components/ui";

// What a quotation can become next (the server checks the same rules).
const NEXT: Record<QuotationStatus, QuotationStatus[]> = {
  DRAFT: ["ISSUED", "CANCELLED"], ISSUED: ["ACCEPTED", "REJECTED", "EXPIRED", "CANCELLED"],
  SENT: ["ACCEPTED", "REJECTED", "EXPIRED", "CANCELLED"], ACCEPTED: ["CANCELLED"], REJECTED: [], EXPIRED: [], CANCELLED: [],
};
const ACTION_LABELS: Partial<Record<QuotationStatus, string>> = {
  ISSUED: "Issue", ACCEPTED: "Mark accepted", REJECTED: "Mark rejected", EXPIRED: "Mark expired", CANCELLED: "Cancel",
};

export function QuotationDetail() {
  const { id } = useParams();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const { session } = useAuth();
  // Just created: say which lead it went to and what was booked.
  const justMade = (useLocation().state as { lead?: QuotationLead } | null)?.lead;
  const [tab, setTab] = useState<"pricing" | "history" | "documents" | "messages">("pricing");
  const [dialog, setDialog] = useState<"discounts" | "email" | null>(null);
  const q = useQuery({ queryKey: ["quotation", id], queryFn: () => api<Quotation>(`/api/v1/quotations/${id}`) });
  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["quotation", id] });
    qc.invalidateQueries({ queryKey: ["quotations"] });
    qc.invalidateQueries({ queryKey: ["quotation-extra", id] });
  };
  const status = useMutation({
    // The version on screen goes with it: if the price changed meanwhile, the server refuses and the page reloads.
    mutationFn: (to: QuotationStatus) => api(`/api/v1/quotations/${id}/status`, {
      method: "PUT", headers: { "If-Match": `"${q.data?.version}"` }, body: { status: to } }),
    onSettled: refresh,
  });
  const pdf = useMutation({
    mutationFn: async (show: typeof openPdf) => show(await api<Response>(`/api/v1/quotations/${id}/pdf`, { raw: true })),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["quotation-extra", id] }),
  });

  if (q.isLoading) return <p className="muted">Loading…</p>;
  if (!q.data) return <ErrorText error={q.error} />;
  const quote = q.data;
  const role = session?.active_tenant?.role;
  const mine = quote.created_by === session?.active_tenant?.membership_id;
  const canChange = role === "OWNER" || mine;
  const gone = quote.customer.deleted;
  const sendable = !gone && ["ISSUED", "SENT", "ACCEPTED"].includes(quote.status);
  const editable = !gone && ["DRAFT", "ISSUED", "SENT", "ACCEPTED"].includes(quote.status);

  return (
    <div className="stack">
      <PageHeader title={quote.number}>
        <Status value={quote.status} />
        {!gone && <>
          <button onClick={() => pdf.mutate(printPdf)} disabled={pdf.isPending}>Print</button>
          <button onClick={() => pdf.mutate(openPdf)} disabled={pdf.isPending}>Open PDF</button>
        </>}
        {canChange && sendable && <button onClick={() => setDialog("email")}>Send by email</button>}
        {canChange && editable && <button onClick={() => setDialog("discounts")}>Change discounts</button>}
        {canChange && NEXT[quote.status].map((s) => (
          <button key={s} className={s === "ISSUED" ? "primary" : s === "CANCELLED" ? "danger" : ""}
            disabled={status.isPending}
            onClick={() => { if (s !== "CANCELLED" || confirm("Cancel this quotation? This can't be undone.")) status.mutate(s); }}>
            {ACTION_LABELS[s]}
          </button>
        ))}
      </PageHeader>
      {justMade && (
        <p className="card success" role="status">
          {justMade.created ? "A new lead was started" : "Added to the customer's lead"}
          {justMade.follow_up_id && ", with a call-back booked"}{justMade.test_ride_id && (justMade.follow_up_id ? " and a test ride" : ", with a test ride booked")}.{" "}
          <Link to={`/leads/${justMade.id}`}>Open the lead</Link>
        </p>
      )}
      {gone && <p className="card muted">This customer was deleted, and the quotation's PDFs with them. The figures are kept for your records.</p>}
      <ErrorText error={status.error ?? pdf.error} />
      <section className="card">
        <dl className="facts">
          <dt>Customer</dt><dd>{quote.customer.name}{quote.customer.phone && ` · ${quote.customer.phone}`}</dd>
          <dt>Payment</dt><dd>{titleCase(quote.payment_mode)}</dd>
          <dt>Valid until</dt><dd>{day(quote.valid_until)}</dd>
          <dt>Created</dt><dd>{when(quote.created_at)}</dd>
          {quote.issued_at && <><dt>Issued</dt><dd>{when(quote.issued_at)}</dd></>}
          <dt>Version</dt><dd>{quote.version}</dd>
          {quote.notes && <><dt>Notes</dt><dd>{quote.notes}</dd></>}
        </dl>
        {!canChange && <p className="muted small">You can view this quotation; only its creator or the Owner can change it.</p>}
      </section>

      <div className="tabs" role="tablist">
        {(["pricing", "history", "documents", "messages"] as const).map((t) => (
          <button type="button" key={t} role="tab" aria-selected={tab === t} className={tab === t ? "on" : ""} onClick={() => setTab(t)}>
            {titleCase(t)}</button>
        ))}
      </div>
      {tab === "pricing" && <Pricing options={[quote.primary, ...(quote.comparison ? [quote.comparison] : [])]} />}
      {tab === "history" && <History id={quote.id} />}
      {tab === "documents" && <Documents id={quote.id} gone={gone} />}
      {tab === "messages" && <Messages id={quote.id} />}
      <button className="link" onClick={() => navigate("/quotations")}>← All quotations</button>

      {dialog === "discounts" && <DiscountDialog quote={quote} onClose={() => setDialog(null)} onDone={refresh} />}
      {dialog === "email" && <SendDialog quote={quote} channel="email" onClose={() => setDialog(null)} onDone={refresh} />}
    </div>
  );
}

function Pricing({ options }: { options: QuotationOption[] }) {
  const rows: [string, (o: QuotationOption) => string | null][] = [
    ["Ex-showroom price", (o) => rupees(o.ex_showroom_price)], ["Insurance", (o) => rupees(o.insurance_price)],
    ["RTO", (o) => rupees(o.rto_price)], ["Other charges", (o) => rupees(o.other_charges)],
    ["Accessories", (o) => rupees(o.accessories_total)], ["Additional items", (o) => rupees(o.custom_items_total)],
    ["On-road price", (o) => rupees(o.on_road_price)],
    ["Offer", (o) => (Number(o.offer_discount) ? `− ${rupees(o.offer_discount)}${o.offer ? ` (${o.offer.title})` : ""}` : null)],
    ["Government discount", (o) => (Number(o.government_discount.amount) ? `− ${rupees(o.government_discount.amount)}` : null)],
    ["Company discount", (o) => (Number(o.company_discount.amount) ? `− ${rupees(o.company_discount.amount)}` : null)],
  ];
  return (
    <section className="card">
      <table>
        <thead><tr><th />{options.map((o) => <th key={o.position} className="num">{o.vehicle}</th>)}</tr></thead>
        <tbody>
          {rows.filter(([, f]) => options.some((o) => f(o) !== null && f(o) !== "₹0.00")).map(([label, f]) => (
            <tr key={label}><td>{label}</td>{options.map((o) => <td key={o.position} className="num">{f(o) ?? "—"}</td>)}</tr>
          ))}
          <tr><td><strong>Final price</strong></td>
            {options.map((o) => <td key={o.position} className="num"><strong>{rupees(o.final_price)}</strong></td>)}</tr>
        </tbody>
      </table>
      {options.map((o) => (o.accessories.length || o.custom_items.length) ? (
        <p key={o.position} className="muted small">{o.vehicle}: {[...o.accessories.map((a) => a.name),
          ...o.custom_items.map((c) => c.label)].join(", ")}</p>
      ) : null)}
    </section>
  );
}

function History({ id }: { id: string }) {
  const h = useQuery({
    queryKey: ["quotation-extra", id, "history"],
    queryFn: () => api<{ integrity_ok: boolean; events: HistoryEvent[] }>(`/api/v1/quotations/${id}/history`),
  });
  if (!h.data) return <ErrorText error={h.error} />;
  return (
    <section className="card stack">
      <p className={h.data.integrity_ok ? "success" : "error"}>
        {h.data.integrity_ok ? "History verified: no record has been altered." : "Warning: this history failed its integrity check."}
      </p>
      <ul className="timeline">
        {h.data.events.map((e) => (
          <li key={e.sequence}>
            <strong>{titleCase(e.operation)}</strong> <span className="muted small">· {when(e.at)} · v{e.version} ·
              {" "}{titleCase(e.actor_role)}</span>
            {e.reason && <div className="small">Reason: {e.reason}</div>}
            {e.changes.length > 0 && (
              <div className="small muted">{e.changes.map((c) => `${titleCase(c.field.replace(/^option\d\./, ""))}: ` +
                `${fmt(c.old, c.field)} → ${fmt(c.new, c.field)}`).join(" · ")}</div>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}

const MONEY_FIELD = /price|total|discount|amount/;
const fmt = (v: unknown, field = "") => {
  if (v && typeof v === "object" && "amount" in (v as object)) return rupees((v as { amount: string }).amount);
  if (v === null || v === undefined) return "—";
  if (MONEY_FIELD.test(field) && /^-?\d+(\.\d+)?$/.test(String(v))) return rupees(String(v));
  const s = String(v);
  return /^[A-Z_]+$/.test(s) ? titleCase(s) : s; // statuses such as ISSUED read as "Issued"
};

function Documents({ id, gone }: { id: string; gone: boolean }) {
  const d = useQuery({ queryKey: ["quotation-extra", id, "documents"],
    queryFn: () => api<QuotationDocument[]>(`/api/v1/quotations/${id}/documents`) });
  const get = useMutation({
    mutationFn: async (doc: QuotationDocument) =>
      download(await api<Response>(`/api/v1/quotations/${id}/documents/${doc.id}/pdf`, { raw: true }), `quotation-v${doc.version}.pdf`),
  });
  return (
    <section className="card">
      {d.data?.length ? (
        <table>
          <thead><tr><th>Version</th><th>Made</th><th>For</th><th /></tr></thead>
          <tbody>{d.data.map((doc) => (
            <tr key={doc.id}><td>v{doc.version}</td><td>{when(doc.generated_at)}</td><td>{titleCase(doc.source)}</td>
              <td>{gone ? <span className="muted">Deleted</span> : <button className="link" onClick={() => get.mutate(doc)}>Download</button>}</td></tr>
          ))}</tbody>
        </table>
      ) : <Empty>No stored PDFs yet. One is saved when the issued quotation is printed or sent.</Empty>}
      <ErrorText error={get.error} />
    </section>
  );
}

function Messages({ id }: { id: string }) {
  const qc = useQueryClient();
  const m = useQuery({ queryKey: ["quotation-extra", id, "messages"], refetchInterval: 5_000,
    queryFn: () => api<Message[]>(`/api/v1/quotations/${id}/messages`) });
  // A delivered message moves an issued quotation to Sent on the server: refresh the quotation when that happens.
  const delivered = m.data?.filter((x) => x.status === "COMPLETED").length ?? 0;
  useEffect(() => {
    if (delivered) qc.invalidateQueries({ queryKey: ["quotation", id] });
  }, [delivered, id, qc]);
  return (
    <section className="card">
      {m.data?.length ? (
        <table>
          <thead><tr><th>Channel</th><th>To</th><th>Status</th><th>Sent</th><th>Note</th></tr></thead>
          <tbody>{m.data.map((msg) => (
            <tr key={msg.id}><td>{titleCase(msg.channel)}{msg.kind !== "QUOTATION" && <span className="muted small"> · automatic reminder</span>}</td><td>{msg.recipient}</td><td><Status value={msg.status} /></td>
              <td>{when(msg.dispatched_at)}</td><td className="small muted">{msg.error_code ?? ""}</td></tr>
          ))}</tbody>
        </table>
      ) : <Empty>Nothing sent yet.</Empty>}
    </section>
  );
}

function DiscountDialog({ quote, onClose, onDone }: { quote: Quotation; onClose: () => void; onDone: () => void }) {
  const opt = (o: QuotationOption | null) => o && {
    government: { type: o.government_discount.type, value: o.government_discount.value },
    company: { type: o.company_discount.type, value: o.company_discount.value } };
  const [main, setMain] = useState(opt(quote.primary)!);
  const [cmp, setCmp] = useState(opt(quote.comparison));
  const [reason, setReason] = useState("");
  const save = useMutation({
    mutationFn: () => api(`/api/v1/quotations/${quote.id}/discounts`, {
      method: "PUT", headers: { "If-Match": `"${quote.version}"` },
      body: { government_discount: main.government, company_discount: main.company,
        compare_government_discount: cmp?.government ?? null, compare_company_discount: cmp?.company ?? null,
        reason: reason || null },
    }),
    onSuccess: () => { onDone(); onClose(); },
  });
  type D = { type: "AMOUNT" | "PERCENTAGE"; value: string };
  const row = (label: string, d: D, set: (d: D) => void) => (
    <div className="grid-2">
      <label>{label}
        <select value={d.type} onChange={(e) => set({ ...d, type: e.target.value as D["type"] })}>
          <option value="AMOUNT">Amount (₹)</option><option value="PERCENTAGE">% of ex-showroom</option>
        </select>
      </label>
      <label>Value<input inputMode="decimal" value={d.value} onChange={(e) => set({ ...d, value: e.target.value })} /></label>
    </div>
  );
  return (
    <Modal open title="Change discounts" onClose={onClose} busy={save.isPending} onSubmit={() => save.mutate()}>
      <strong>{quote.primary.vehicle}</strong>
      {row("Government discount", main.government, (g) => setMain({ ...main, government: g }))}
      {row("Company discount", main.company, (c) => setMain({ ...main, company: c }))}
      {cmp && quote.comparison && <>
        <strong>{quote.comparison.vehicle}</strong>
        {row("Government discount", cmp.government, (g) => setCmp({ ...cmp, government: g }))}
        {row("Company discount", cmp.company, (c) => setCmp({ ...cmp, company: c }))}
      </>}
      {quote.status !== "DRAFT" && (
        <label>Reason for the change (required after issuing)
          <input value={reason} onChange={(e) => setReason(e.target.value)} required /></label>
      )}
      <p className="muted small">The quotation keeps its vehicle prices; only the discounts are recalculated.</p>
      <ErrorText error={save.error} />
    </Modal>
  );
}

// WhatsApp isn't offered until Meta sending is ready; add its button back in QuotationDetail then.
function SendDialog({ quote, channel, onClose, onDone }: {
  quote: Quotation; channel: "email" | "whatsapp"; onClose: () => void; onDone: () => void;
}) {
  const [key] = useState(newKey); // one key per dialog: a double click can't send twice
  const [email, setEmail] = useState("");
  const saved = quote.customer.email;
  const [other, setOther] = useState(!saved); // no address on file: ask for one
  const [sent, setSent] = useState<Message | null>(null);
  const send = useMutation({
    mutationFn: () => api<Message>(`/api/v1/quotations/${quote.id}/send-${channel}`, {
      headers: { "Idempotency-Key": key }, body: channel === "email" && other && email ? { email } : {},
    }),
    onSuccess: (m) => { setSent(m); onDone(); },
  });
  return (
    <Modal open title={channel === "email" ? "Send by email" : "Send on WhatsApp"} onClose={onClose}
      busy={send.isPending} submitLabel="Send" onSubmit={sent ? undefined : () => send.mutate()}>
      {sent ? (
        <p className="success">Queued for {sent.recipient}. Its progress shows under Messages.</p>
      ) : (
        <>
          <p>The stored PDF of this quotation (version {quote.version}) goes to {quote.customer.name}.</p>
          {channel === "email" && !other && (
            <p>To: <strong>{saved}</strong>{" "}
              <button type="button" className="link" onClick={() => setOther(true)}>Change</button></p>
          )}
          {channel === "email" && other && (
            <label>{saved ? "Send to a different address" : "Customer's email address"}
              <input type="email" value={email} onChange={(e) => setEmail(e.target.value)} required={!saved}
                autoFocus placeholder="name@example.com" />
              {saved && <button type="button" className="link small" onClick={() => { setOther(false); setEmail(""); }}>
                Use {saved}</button>}
            </label>
          )}
          {channel === "whatsapp" && <p className="muted small">Needs the customer's recorded WhatsApp consent.</p>}
        </>
      )}
      <ErrorText error={send.error} />
    </Modal>
  );
}
