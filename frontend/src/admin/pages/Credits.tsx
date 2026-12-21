import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { rupees, when } from "../../components/format";
import { Meter } from "../../components/Meter";
import { Empty, ErrorText, Modal, PageHeader } from "../../components/ui";
import { A, api } from "../api";
import { useStuckPayments, type StuckPayment } from "../Layout";

interface Usage { limit: number; used: number; on_credit: number; left: number; failed: number; forecast: number | null }
interface Room { id: string; name: string; email: Usage; whatsapp: Usage; credits_left: number; short_by: number }
interface View {
  period: string; price: string | null; channels: { email: Usage; whatsapp: Usage };
  credits: { sold: number; given: number; used: number; left: number; income_this_month: string };
  showrooms: Room[]; payments_needing_attention: number;
}
const n = (v: number) => v.toLocaleString("en-IN");

export function Credits() {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["credits"], queryFn: () => api<View>(`${A}/credits`) });
  const stuck = useStuckPayments();
  const [price, setPrice] = useState("");
  const [giving, setGiving] = useState<Room | null>(null);
  const [credits, setCredits] = useState("");
  const [reason, setReason] = useState("");
  const [settling, setSettling] = useState<StuckPayment | null>(null);
  const [note, setNote] = useState("");
  const saved = q.data?.price ?? null;
  useEffect(() => setPrice(saved ?? ""), [saved]);
  const refresh = () => ["credits", "online-payments", "activity"].forEach((k) => qc.invalidateQueries({ queryKey: [k] }));
  const save = useMutation({
    mutationFn: (value: string | null) => api(`${A}/credits/price`, { method: "PUT", body: { credit_price: value } }), onSuccess: refresh });
  const give = useMutation({
    mutationFn: () => api(`${A}/showrooms/${giving!.id}/credits`, { body: { credits: Number(credits), reason: reason.trim() } }),
    onSuccess: () => { setGiving(null); refresh(); } });
  const settle = useMutation({
    mutationFn: () => api(`${A}/online-payments/${settling!.id}/resolve`, { body: { note: note.trim() } }),
    onSuccess: () => { setSettling(null); refresh(); } });

  const d = q.data;
  if (!d) return q.isLoading ? <p className="muted">Loading…</p> : <ErrorText error={q.error} />;
  const month = new Date(`${d.period}-01T00:00:00+05:30`).toLocaleDateString("en-IN", { month: "long", year: "numeric", timeZone: "Asia/Kolkata" });
  const early = d.channels.email.forecast === null;

  return (
    <div className="stack">
      <PageHeader title="Messages & credits" />
      {!!stuck.data?.length && (
        <section className="card notice warn" style={{ display: "block" }}>
          <h2>Payments that need you</h2>
          <p>The money arrived, but something changed in between so it wasn't applied. Refund it in Razorpay, or put it right on the showroom's page, then note what you did.</p>
          <table><thead><tr><th>Showroom</th><th>For</th><th className="num">Amount</th><th>Paid</th><th>Why</th><th /></tr></thead>
            <tbody>{stuck.data.map((p) => (
              <tr key={p.id}><td><Link to={`/showrooms/${p.tenant_id}`}>{p.showroom}</Link></td><td>{p.credits ? `${n(p.credits)} credits` : p.plan_code}</td>
                <td className="num">{rupees(p.amount)}</td><td className="small">{when(p.paid_at)}</td><td className="small">{p.problem}<div className="muted">{p.provider_payment_id}</div></td>
                <td><button onClick={() => { settle.reset(); setNote(""); setSettling(p); }}>Mark as handled</button></td></tr>))}</tbody></table>
        </section>
      )}
      <section className="tiles">
        <div className="tile"><span className="tile-value">{n(d.credits.left)}</span><span className="tile-label">Credits not used yet</span></div>
        <div className="tile"><span className="tile-value">{n(d.credits.used)}</span><span className="tile-label">Credits used</span></div>
        <div className="tile"><span className="tile-value">{n(d.credits.sold)}</span><span className="tile-label">Credits sold{d.credits.given > 0 && `, ${n(d.credits.given)} given`}</span></div>
        <div className="tile"><span className="tile-value">{rupees(d.credits.income_this_month)}</span><span className="tile-label">From credits this month</span></div>
      </section>
      <div className="two-col">
        <section className="card">
          <h2>All showrooms, {month}</h2>
          <Meter label="Email" used={d.channels.email.used - d.channels.email.on_credit} limit={d.channels.email.limit} forecast={d.channels.email.forecast} />
          <Meter label="WhatsApp" used={d.channels.whatsapp.used - d.channels.whatsapp.on_credit} limit={d.channels.whatsapp.limit} forecast={d.channels.whatsapp.forecast} />
          <p className="muted small">{early ? "The month-end estimate appears from the 4th, once there are a few days to go by." : "The month-end estimate assumes messages keep going out at this month's pace."}</p>
        </section>
        <section className="card">
          <h2>Price of one credit</h2>
          <p>{saved ? <>On sale at <strong>{rupees(saved)}</strong>.</> : "Not on sale: showrooms can't buy credits until you set a price."}</p>
          <form onSubmit={(e) => { e.preventDefault(); save.mutate(price); }}>
            <label>Price in rupees<input type="number" inputMode="decimal" min="0.01" max="1000" step="0.01" required value={price} onChange={(e) => setPrice(e.target.value)} /></label>
            <p className="muted small">One credit sends one WhatsApp message or email. Set it above what WhatsApp costs you per message. A new price applies to new purchases only.</p>
            <ErrorText error={save.error} />
            <div className="actions">
              <button className="primary" type="submit" disabled={save.isPending || !price || Number(price) === Number(saved)}>Save price</button>
              {saved && <button type="button" className="link" disabled={save.isPending} onClick={() => { if (confirm("Stop selling credits? Credits already bought keep working.")) save.mutate(null); }}>Stop selling</button>}
            </div>
          </form>
        </section>
      </div>
      <section className="card">
        <h2>By showroom</h2>
        {d.showrooms.length ? (
          <table>
            <thead><tr><th>Showroom</th><th className="num">Email</th><th className="num">WhatsApp</th><th className="num">Credits left</th><th>By month end</th><th /></tr></thead>
            <tbody>{d.showrooms.map((r) => (
              <tr key={r.id}><td><Link to={`/showrooms/${r.id}`}>{r.name}</Link></td>
                {[r.email, r.whatsapp].map((u, i) => <td key={i} className="num">{n(u.used)} <span className="muted">of {n(u.limit)}</span></td>)}
                <td className="num">{n(r.credits_left)}</td>
                <td>{r.email.forecast === null ? <span className="muted">Too early to say</span>
                  : r.short_by > 0 ? <span className="warn-text">About {n(r.short_by)} short</span> : "Enough"}</td>
                <td><button onClick={() => { give.reset(); setCredits(""); setReason(""); setGiving(r); }}>Add credits</button></td></tr>))}</tbody>
          </table>
        ) : <Empty>No open showrooms yet.</Empty>}
      </section>
      {giving && (
        <Modal open title={`Add credits to ${giving.name}`} submitLabel="Add credits" busy={give.isPending} onClose={() => setGiving(null)} onSubmit={() => give.mutate()}>
          <p>For a gift, a correction, or credits paid for some other way. They can't be taken back.</p>
          <label>Credits<input type="number" min={1} max={100000} step={1} required value={credits} onChange={(e) => setCredits(e.target.value)} /></label>
          <label>Reason (the showroom sees this)<input required minLength={3} maxLength={500} value={reason} onChange={(e) => setReason(e.target.value)} /></label>
          <ErrorText error={give.error} />
        </Modal>
      )}
      {settling && (
        <Modal open title="Mark as handled" submitLabel="Save" busy={settle.isPending} onClose={() => setSettling(null)} onSubmit={() => settle.mutate()}>
          <p>{settling.showroom} paid {rupees(settling.amount)}. This only keeps a note: it doesn't refund anything.</p>
          <label>What did you do?<input required minLength={3} maxLength={500} value={note} onChange={(e) => setNote(e.target.value)} placeholder="Refunded in Razorpay" /></label>
          <ErrorText error={settle.error} />
        </Modal>
      )}
    </div>
  );
}
