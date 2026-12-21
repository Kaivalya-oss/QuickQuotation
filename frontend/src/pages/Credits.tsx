import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api } from "../api/client";
import { day, rupees } from "../components/format";
import { Meter } from "../components/Meter";
import { times, usePayment } from "../components/payment";
import { Empty, ErrorText, PageHeader } from "../components/ui";

interface Channel { included: boolean; limit: number; consumed: number; reserved: number; on_credit: number; resets_at: string; forecast: number | null }
interface CreditsView {
  channels: Record<"email" | "whatsapp", Channel>;
  credits_left: number; price: string | null; online_payments: boolean;
  history: { id: string; credits: number; at: string; by: string | null; amount: string | null; reason: string | null }[];
}
const PACKS = [100, 250, 500, 1000];
const MOST = 100_000;

export function Credits() {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["credits"], queryFn: () => api<CreditsView>("/api/v1/showroom/credits") });
  const [count, setCount] = useState("100");
  const pay = usePayment("Message credits", "Your credits have been added.", () => ["credits", "messaging-usage"].forEach((k) => qc.invalidateQueries({ queryKey: [k] })));
  const d = q.data;
  if (!d) return q.isLoading ? <p className="muted">Loading…</p> : <ErrorText error={q.error} />;

  const n = Number(count);
  const valid = Number.isInteger(n) && n >= 1 && n <= MOST;
  const total = d.price && valid ? times(d.price, n) : null;
  const channels = (["email", "whatsapp"] as const).filter((c) => d.channels[c].included);

  return (
    <div className="stack">
      <PageHeader title="Message credits" />
      {pay.element}
      <div className="two-col">
        <section className="card">
          <h2>This month's allowance</h2>
          {channels.length === 0 && <p className="muted">Your plan doesn't include sending messages.</p>}
          {channels.map((c) => {
            const ch = d.channels[c];
            return <Meter key={c} label={c === "email" ? "Email" : "WhatsApp"} limit={ch.limit} forecast={ch.forecast}
              used={ch.consumed + ch.reserved - ch.on_credit} />;
          })}
          {channels[0] && <p className="muted small">Comes with your plan and starts again on {day(d.channels[channels[0]].resets_at)}. Unused messages don't carry over.</p>}
        </section>
        <section className="card">
          <h2>Extra credits</h2>
          <p><span className="tile-value">{d.credits_left.toLocaleString("en-IN")}</span> <span className="muted">left</span></p>
          <p className="muted small">1 credit sends 1 message, WhatsApp or email. Credits are only used once the allowance runs out, and they don't expire.
            Automatic reminders to customers never use them.</p>
          {d.price && d.online_payments && channels.length > 0 ? (
            <form className="stack" onSubmit={(e) => { e.preventDefault(); if (total) pay.start({ credits: n, amount: total }); }}>
              <div className="actions" role="group" aria-label="Quick amounts">
                {PACKS.map((p) => <button key={p} type="button" aria-pressed={n === p} className={n === p ? "on" : ""} onClick={() => setCount(String(p))}>{p.toLocaleString("en-IN")}</button>)}
              </div>
              <label>How many credits<input type="number" inputMode="numeric" min={1} max={MOST} step={1} required value={count} onChange={(e) => setCount(e.target.value)} /></label>
              <p>{rupees(d.price)} each{total && <> · <strong>{rupees(total)} in all</strong></>}</p>
              <div className="actions"><button className="primary" type="submit" disabled={!total || pay.busy}>{total ? `Pay ${rupees(total)}` : "Pay"}</button></div>
            </form>
          ) : <p className="muted">Buying credits online isn't available{channels.length ? " yet" : " on this plan"}.</p>}
        </section>
      </div>
      <section className="card">
        <h2>Credits added</h2>
        {d.history.length ? (
          <table><thead><tr><th>Date</th><th className="num">Credits</th><th className="num">Paid</th><th>By</th></tr></thead>
            <tbody>{d.history.map((h) => (
              <tr key={h.id}><td>{day(h.at)}</td><td className="num">{h.credits.toLocaleString("en-IN")}</td><td className="num">{h.amount ? rupees(h.amount) : "—"}</td>
                <td>{h.amount ? h.by ?? "—" : `QuickQuotation: ${h.reason}`}</td></tr>))}</tbody></table>
        ) : <Empty>No credits yet.</Empty>}
      </section>
    </div>
  );
}
