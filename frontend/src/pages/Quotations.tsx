import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { api, type Page } from "../api/client";
import type { Accessory, Customer, Offer, Quotation, QuotationLead } from "../api/types";
import { day, rupees } from "../components/format";
import { Empty, ErrorText, PageHeader, Pager, Status, printPdf } from "../components/ui";

import { SOURCES } from "../components/source";
import { UrgencySelect } from "../components/urgency";
import type { Urgency } from "../api/types";
import { useVariants, vehicleName } from "./Vehicles";

const STATUSES = ["DRAFT", "ISSUED", "SENT", "ACCEPTED", "REJECTED", "EXPIRED", "CANCELLED"];

export function Quotations() {
  const navigate = useNavigate();
  const [status, setStatus] = useState("");
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(1);
  const list = useQuery({
    queryKey: ["quotations", status, search, page],
    queryFn: () => api<Page<Quotation>>(`/api/v1/quotations?page=${page}&page_size=20${status ? `&status=${status}` : ""}` +
      `&search=${encodeURIComponent(search)}`),
  });
  const print = useMutation({
    mutationFn: async (id: string) => printPdf(await api<Response>(`/api/v1/quotations/${id}/pdf`, { raw: true })),
  });
  return (
    <div className="stack">
      <PageHeader title="Quotations">
        <button className="primary" onClick={() => navigate("/quotations/new")}>New quotation</button>
      </PageHeader>
      <section className="card">
        <div className="toolbar">
          <input type="search" placeholder="Search number, customer or phone" value={search}
            onChange={(e) => { setSearch(e.target.value); setPage(1); }} aria-label="Search quotations" />
          <select value={status} onChange={(e) => { setStatus(e.target.value); setPage(1); }} aria-label="Status">
            <option value="">All statuses</option>
            {STATUSES.map((s) => <option key={s} value={s}>{s[0] + s.slice(1).toLowerCase()}</option>)}
          </select>
        </div>
        {list.data?.items.length ? (
          <table>
            <thead><tr><th>Number</th><th>Customer</th><th>Vehicle</th><th className="num">Final price</th>
              <th>Status</th><th>Created</th><th /></tr></thead>
            <tbody>
              {list.data.items.map((q) => (
                <tr key={q.id} className="clickable" onClick={() => navigate(`/quotations/${q.id}`)}>
                  <td>{q.number}</td><td>{q.customer.name}</td>
                  <td>{q.primary.vehicle}{q.comparison && <span className="muted small"> vs {q.comparison.vehicle}</span>}</td>
                  <td className="num">{rupees(q.primary.final_price)}</td>
                  <td><Status value={q.status} /></td><td>{day(q.created_at)}</td>
                  <td>{!q.customer.deleted && <button className="link" disabled={print.isPending} aria-label={`Print ${q.number}`}
                    onClick={(e) => { e.stopPropagation(); print.mutate(q.id); }}>Print</button>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : <Empty>{list.isLoading ? "Loading…" : "No quotations yet."}</Empty>}
        <ErrorText error={list.error ?? print.error} />
        {list.data && <Pager page={page} pages={list.data.pages} onPage={setPage} />}
      </section>
    </div>
  );
}

type Disc = { type: "AMOUNT" | "PERCENTAGE"; value: string };
interface OptionDraft { variant_id: string; accessory_ids: string[]; offer_id: string; government: Disc; company: Disc }
const emptyOption = (): OptionDraft => ({ variant_id: "", accessory_ids: [], offer_id: "",
  government: { type: "AMOUNT", value: "0" }, company: { type: "AMOUNT", value: "0" } });

export function QuotationNew() {
  const navigate = useNavigate();
  const qc = useQueryClient();
  // Opened from a lead: /quotations/new?lead=…&customer=… adds the quotation to that lead.
  const [params] = useSearchParams();
  const fromLead = params.get("lead");
  const fromCustomer = useQuery({
    queryKey: ["customer", params.get("customer")], enabled: !!params.get("customer"),
    queryFn: () => api<Customer>(`/api/v1/customers/${params.get("customer")}`),
  });
  // The customer saved by this form (kept if the quotation then fails, so a retry doesn't duplicate it).
  const [picked, setCustomer] = useState<Customer | null>(null);
  const customer = picked ?? fromCustomer.data ?? null;
  const [newCustomer, setNewCustomer] = useState({ name: "", phone: "", email: "", city: "", whatsapp_consent: false });
  // Once a full 10-digit mobile number is typed, look it up: if that customer exists, use them.
  const digits = newCustomer.phone.replace(/\D/g, "").slice(-10);
  const lookup = useQuery({
    queryKey: ["customer-by-phone", digits], enabled: digits.length === 10 && !customer,
    queryFn: () => api<Page<Customer>>(`/api/v1/customers?page_size=5&search=${digits}`),
  });
  const match = digits.length === 10
    ? lookup.data?.items.find((c) => c.phone.replace(/\D/g, "").endsWith(digits)) ?? null : null;
  const existing = customer ?? match;
  const [main, setMain] = useState<OptionDraft>(emptyOption);
  const [compare, setCompare] = useState<OptionDraft | null>(null);
  const [custom, setCustom] = useState<{ label: string; amount: string }[]>([]);
  const [paymentMode, setPaymentMode] = useState<"CASH" | "FINANCE">("CASH");
  const [validUntil, setValidUntil] = useState("");
  const [notes, setNotes] = useState("");
  const [source, setSource] = useState("");
  const [urgency, setUrgency] = useState<Urgency | "">("");
  const [callBack, setCallBack] = useState("");
  const [testRide, setTestRide] = useState("");
  const iso = (local: string) => (local ? new Date(local).toISOString() : null);

  const create = useMutation({
    mutationFn: async () => {
      // A new customer is saved first. If the quotation then fails, the saved customer stays selected, so
      // fixing the error and saving again doesn't create the customer twice.
      let target = existing;
      if (!target) {
        target = await api<Customer>("/api/v1/customers", { body: { ...newCustomer,
          email: newCustomer.email || null, city: newCustomer.city || null } });
        setCustomer(target);
        qc.invalidateQueries({ queryKey: ["customers"] });
      }
      return api<Quotation & { lead: QuotationLead }>("/api/v1/quotations", { body: {
      customer_id: target.id, variant_id: main.variant_id, accessory_ids: main.accessory_ids,
      offer_id: main.offer_id || null, government_discount: main.government, company_discount: main.company,
      compare_variant_id: compare?.variant_id || null, compare_accessory_ids: compare?.accessory_ids ?? [],
      compare_offer_id: compare?.offer_id || null,
      compare_government_discount: compare ? compare.government : null,
      compare_company_discount: compare ? compare.company : null,
      custom_items: custom.filter((c) => c.label && c.amount), payment_mode: paymentMode,
      valid_until: validUntil || null, notes: notes || null,
      lead_id: fromLead, source: source || null, urgency: urgency || null, call_back_at: iso(callBack), test_ride_at: iso(testRide),
    } });
    },
    onSuccess: (q) => {
      ["quotations", "leads", "lead", "follow-ups", "test-rides"].forEach((k) => qc.invalidateQueries({ queryKey: [k] }));
      navigate(`/quotations/${q.id}`, { state: { lead: q.lead } });
    },
  });
  const customerReady = !!existing || (!!newCustomer.name.trim() && digits.length === 10);
  const setNew = (k: keyof typeof newCustomer) => (e: { target: { value: string; checked?: boolean; type?: string } }) =>
    setNewCustomer({ ...newCustomer, [k]: e.target.type === "checkbox" ? e.target.checked : e.target.value });

  return (
    <div className="stack">
      <PageHeader title="New quotation" />
      <form className="stack" onSubmit={(e) => { e.preventDefault(); create.mutate(); }}>
        <section className="card stack">
          <h2>Customer</h2>
          {existing ? (
            <div className="existing-customer" role="status">
              <span className="status green">{picked && !match ? "New customer saved" : "Existing customer"}</span>
              <p><strong>{existing.name}</strong> · {existing.phone}{existing.email ? ` · ${existing.email}` : ""}
                {existing.city ? ` · ${existing.city}` : ""}</p>
              <p className="muted small">This quotation will be for them.{" "}
                {!fromLead && <button type="button" className="link" onClick={() => {
                  setCustomer(null); setNewCustomer({ ...newCustomer, phone: "" });
                }}>Not them? Change the number</button>}</p>
            </div>
          ) : (
            <>
              <div className="grid-2">
                <label>Mobile<input value={newCustomer.phone} onChange={setNew("phone")} required inputMode="tel"
                  placeholder="98765 43210" autoFocus /></label>
                <label>Name<input value={newCustomer.name} onChange={setNew("name")} required maxLength={150} /></label>
                <label>Email<input type="email" value={newCustomer.email} onChange={setNew("email")} /></label>
                <label>City<input value={newCustomer.city} onChange={setNew("city")} /></label>
              </div>
              <label className="check">
                <input type="checkbox" checked={newCustomer.whatsapp_consent} onChange={setNew("whatsapp_consent")} />
                The customer agreed to receive quotations on WhatsApp
              </label>
              <p className="muted small">
                {digits.length === 10 && lookup.isFetching ? "Checking the number…"
                  : digits.length === 10 ? "New customer: they're saved together with the quotation."
                    : "Enter the mobile number first; if they're already a customer, their details appear."}
              </p>
            </>
          )}
        </section>

        <section className="card stack">
          <UrgencySelect value={urgency} onChange={setUrgency} none="Not asked" />
          {!fromLead && (
            <label>How did they find us?
              <select value={source} onChange={(e) => setSource(e.target.value)}>
                <option value="">Not asked</option>
                {SOURCES.map((x) => <option key={x} value={x}>{x}</option>)}
              </select>
            </label>
          )}
          <p className="muted small">Saved on the customer's lead. "Not asked" changes nothing there{!fromLead && ", and a source already recorded is kept"}.</p>
        </section>

        <OptionEditor title="Vehicle" value={main} onChange={setMain} exclude={compare?.variant_id} />
        {compare ? (
          <OptionEditor title="Compare with" value={compare} onChange={setCompare} exclude={main.variant_id}
            onRemove={() => setCompare(null)} />
        ) : (
          <button type="button" onClick={() => setCompare(emptyOption())}>Add a second vehicle to compare</button>
        )}

        <section className="card stack">
          <h2>Other details</h2>
          <div className="grid-3">
            <label>Payment
              <select value={paymentMode} onChange={(e) => setPaymentMode(e.target.value as "CASH" | "FINANCE")}>
                <option value="CASH">Cash</option><option value="FINANCE">Finance</option>
              </select>
            </label>
            <label>Valid until<input type="date" value={validUntil} onChange={(e) => setValidUntil(e.target.value)} /></label>
          </div>
          <div className="stack">
            <span className="muted small">Additional items (e.g. extended warranty), added to each vehicle</span>
            {custom.map((c, i) => (
              <div key={i} className="grid-3">
                <input placeholder="Item" value={c.label} aria-label="Item"
                  onChange={(e) => setCustom(custom.map((x, j) => (j === i ? { ...x, label: e.target.value } : x)))} />
                <input placeholder="Amount (₹)" inputMode="decimal" value={c.amount} aria-label="Amount"
                  onChange={(e) => setCustom(custom.map((x, j) => (j === i ? { ...x, amount: e.target.value } : x)))} />
                <button type="button" className="link" onClick={() => setCustom(custom.filter((_, j) => j !== i))}>Remove</button>
              </div>
            ))}
            <button type="button" className="link" onClick={() => setCustom([...custom, { label: "", amount: "" }])}>
              + Add item</button>
          </div>
          <label>Notes<textarea rows={2} value={notes} onChange={(e) => setNotes(e.target.value)} /></label>
        </section>

        <section className="card stack">
          <h2>Next steps <span className="muted small">(optional)</span></h2>
          <div className="grid-2">
            <label>Call back on<input type="datetime-local" value={callBack} onChange={(e) => setCallBack(e.target.value)} /></label>
            <label>Test ride on<input type="datetime-local" value={testRide} onChange={(e) => setTestRide(e.target.value)} /></label>
          </div>
          <p className="muted small">
            {fromLead ? "The quotation is added to the lead you came from."
              : "The quotation is added to this customer's open lead, or a new lead is started for you."}
            {" "}A call-back or test ride is booked on that lead{testRide ? " for the vehicle above" : ""}.</p>
        </section>
        <ErrorText error={create.error} />
        <div className="actions">
          <button className="primary" type="submit" disabled={!customerReady || !main.variant_id || create.isPending}>
            {create.isPending ? "Creating…" : "Create draft quotation"}</button>
          <span className="muted small">Prices and totals are calculated by the server when you save.</span>
        </div>
      </form>
    </div>
  );
}

function OptionEditor({ title, value, onChange, exclude, onRemove }: {
  title: string; value: OptionDraft; onChange: (v: OptionDraft) => void; exclude?: string; onRemove?: () => void;
}) {
  const variants = useVariants();
  const accessories = useQuery({
    queryKey: ["accessories", value.variant_id], enabled: !!value.variant_id,
    queryFn: () => api<Accessory[]>(`/api/v1/catalog/accessories?variant_id=${value.variant_id}`),
  });
  const offers = useQuery({
    queryKey: ["offers", value.variant_id], enabled: !!value.variant_id,
    queryFn: () => api<Offer[]>(`/api/v1/offers?variant_id=${value.variant_id}`),
  });
  const chosen = useMemo(() => variants.data?.items.find((v) => v.id === value.variant_id), [variants.data, value.variant_id]);
  const disc = (key: "government" | "company", label: string) => (
    <div className="grid-2">
      <label>{label}
        <select value={value[key].type} onChange={(e) => onChange({ ...value, [key]: { ...value[key], type: e.target.value } })}>
          <option value="AMOUNT">Amount (₹)</option><option value="PERCENTAGE">% of ex-showroom</option>
        </select>
      </label>
      <label>Value<input inputMode="decimal" value={value[key].value}
        onChange={(e) => onChange({ ...value, [key]: { ...value[key], value: e.target.value } })} /></label>
    </div>
  );
  return (
    <section className="card stack">
      <div className="page-head"><h2>{title}</h2>{onRemove && <button type="button" className="link" onClick={onRemove}>Remove</button>}</div>
      <label>Vehicle
        <select value={value.variant_id} required
          onChange={(e) => onChange({ ...value, variant_id: e.target.value, accessory_ids: [], offer_id: "" })}>
          <option value="">Choose…</option>
          {variants.data?.items.filter((v) => v.id !== exclude).map((v) => (
            <option key={v.id} value={v.id}>{vehicleName(v)} — {rupees(v.ex_showroom_price)}</option>
          ))}
        </select>
      </label>
      {chosen && (
        <p className="muted small">Ex-showroom {rupees(chosen.ex_showroom_price)} · insurance {rupees(chosen.insurance_price)} ·
          RTO {rupees(chosen.rto_price)}</p>
      )}
      {!!accessories.data?.length && (
        <fieldset className="stack">
          <legend className="muted small">Accessories</legend>
          {accessories.data.map((a) => (
            <label key={a.id} className="check">
              <input type="checkbox" checked={value.accessory_ids.includes(a.id)} onChange={(e) => onChange({ ...value,
                accessory_ids: e.target.checked ? [...value.accessory_ids, a.id] : value.accessory_ids.filter((x) => x !== a.id) })} />
              {a.name} ({rupees(a.price)})
            </label>
          ))}
        </fieldset>
      )}
      {!!offers.data?.length && (
        <label>Offer
          <select value={value.offer_id} onChange={(e) => onChange({ ...value, offer_id: e.target.value })}>
            <option value="">No offer</option>
            {offers.data.map((o) => <option key={o.id} value={o.id}>{o.title}</option>)}
          </select>
        </label>
      )}
      {disc("government", "Government discount")}
      {disc("company", "Company discount")}
    </section>
  );
}
