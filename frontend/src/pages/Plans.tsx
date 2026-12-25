import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api } from "../api/client";
import { day, rupees } from "../components/format";
import { usePayment } from "../components/payment";
import { TermSelect, type Term } from "../components/terms";
import { ErrorText, Modal, PageHeader } from "../components/ui";

/** What choosing a plan means today; the server decides (control/orders.py). Absent while online payments are off. */
type Action = "PAY" | "RENEW" | "UPGRADE" | "SWITCH" | "CURRENT" | "BLOCKED";
interface PlanOffer { code: string; name: string; price: string; terms: Term[]; description: string | null; values: Record<string, boolean | number>;
  action?: Action; amount?: string | null }
interface PlanRequest { id: string; from_plan: string | null; to_plan: string; status: string; decided_reason: string | null; created_at: string }
interface PlansView {
  current_plan: string | null;
  paid: boolean;
  online_payments: boolean;
  paid_until: string | null;
  switch: { plan_code: string; effective_at: string; can_cancel: boolean } | null;
  trial_ends_at: string | null;
  request: PlanRequest | null;
  features: { key: string; label: string; kind: "CORE" | "RESTRICTED" | "LIMIT"; available: boolean }[];
  plans: PlanOffer[];
}

export function Plans() {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["plans"], queryFn: () => api<PlansView>("/api/v1/showroom/plans") });
  const [asking, setAsking] = useState<PlanOffer | null>(null);
  const [note, setNote] = useState("");
  const [choosing, setChoosing] = useState<PlanOffer | null>(null);
  const [months, setMonths] = useState(1);
  const pay = usePayment("Plan", "Your plan is up to date.", () => ["plans", "subscription", "me", "credits", "messaging-usage"]
    .forEach((k) => qc.invalidateQueries({ queryKey: [k] })));
  const refresh = () => qc.invalidateQueries({ queryKey: ["plans"] });
  const ask = useMutation({
    mutationFn: () => api("/api/v1/showroom/plans/requests", { body: { plan_code: asking!.code, months, note: note.trim() || null } }),
    onSuccess: () => { setAsking(null); setNote(""); refresh(); },
  });
  const withdraw = useMutation({
    mutationFn: (id: string) => api(`/api/v1/showroom/plans/requests/${id}/withdraw`, { method: "POST" }),
    onSettled: refresh,
  });
  const switchLater = useMutation({
    mutationFn: (code: string) => api("/api/v1/showroom/plans/switch", { body: { plan_code: code } }),
    onSuccess: () => { setChoosing(null); refresh(); },
  });
  const undo = useMutation({
    mutationFn: () => api("/api/v1/showroom/plans/switch", { method: "DELETE" }), onSettled: refresh });

  const d = q.data;
  if (!d) return q.isLoading ? <p className="muted">Loading…</p> : <ErrorText error={q.error} />;
  const nameOf = (code: string | null) => d.plans.find((p) => p.code === code)?.name ?? code ?? "no plan";
  const offers = (d.plans[0]?.terms ?? []).filter((t) => t.discount_percent > 0);
  const pending = d.request?.status === "PENDING" ? d.request : null;
  const choose = (p: PlanOffer) => { switchLater.reset(); setMonths(1); setChoosing(p); };
  const monthly = choosing?.action === "PAY" || choosing?.action === "RENEW";
  const total = !choosing ? "0" : monthly ? choosing.terms.find((t) => t.months === months)!.amount : choosing.amount ?? "0";
  const confirmChoice = () => {
    if (choosing!.action === "SWITCH") return switchLater.mutate(choosing!.code);
    pay.start({ plan_code: choosing!.code, months, amount: total });
    setChoosing(null);
  };
  const button = (p: PlanOffer, i: number) => {
    if (!d.online_payments || !p.action)
      return <button className={i > 0 ? "primary" : ""} disabled={!!pending} onClick={() => { ask.reset(); setMonths(1); setAsking(p); }}>Ask for {p.name}</button>;
    if (p.action === "CURRENT") return null;
    if (p.action === "BLOCKED") return <p className="muted small">Cancel the change above to choose this.</p>;
    const label = { PAY: `Choose ${p.name}`, RENEW: "Add months", UPGRADE: `Move up · ${rupees(p.amount)} now`, SWITCH: "Move down later" }[p.action];
    return <button className={p.action === "RENEW" || p.action === "SWITCH" ? "" : "primary"} disabled={pay.busy} onClick={() => choose(p)}>{label}</button>;
  };

  return (
    <div className="stack">
      <PageHeader title="Plans" />
      {d.trial_ends_at && (
        <p className="muted">{new Date(d.trial_ends_at) > new Date() ? "Your free trial runs until" : "Your free trial ended on"}{" "}
          {day(d.trial_ends_at)}{new Date(d.trial_ends_at) > new Date() ? " and includes the Advanced plan's features, with Basic's staff and message limits." : "."}{" "}
          Choose the plan you want to carry on with. It starts with your first payment.</p>
      )}
      {d.online_payments && d.paid_until && <p className="muted">Paid until {day(d.paid_until)}.</p>}
      {pay.element}
      {d.switch && (
        <div className="card notice success trial" role="status">
          You move to the <strong>{nameOf(d.switch.plan_code)}</strong> plan on {day(d.switch.effective_at)}. Until then everything stays as it is.{" "}
          {d.switch.can_cancel && <button className="link" disabled={undo.isPending} onClick={() => undo.mutate()}>Keep my plan instead</button>}
        </div>
      )}
      <ErrorText error={undo.error} />
      {pending && (
        <div className="card notice success trial" role="status">
          You asked for the <strong>{nameOf(pending.to_plan)}</strong> plan on {day(pending.created_at)}. We'll contact you.{" "}
          <button className="link" disabled={withdraw.isPending} onClick={() => withdraw.mutate(pending.id)}>Withdraw request</button>
        </div>
      )}
      {d.request?.status === "REJECTED" && (
        <div className="card notice warn"><span>Your request for the {nameOf(d.request.to_plan)} plan was declined: {d.request.decided_reason}</span></div>
      )}
      <ErrorText error={withdraw.error} />
      {offers.length > 0 && <p>Pay for longer at once and save: {offers.map((t) => `${t.discount_percent}% for ${t.months === 12 ? "a year" : `${t.months} months`}`).join(", ")}.</p>}
      <div className="plan-grid">
        {d.plans.map((p, i) => {
          const current = p.code === d.current_plan && d.paid;
          const before = d.plans[i - 1];
          // Each plan lists what it adds to the one before it; the first lists everything it has.
          const added = d.features.filter((f) => f.kind !== "LIMIT" && p.values[f.key] === true && before?.values[f.key] !== true);
          const ready = added.filter((f) => f.available);
          const soon = added.filter((f) => !f.available);
          return (
            <section key={p.code} className={`card plan${current ? " current" : ""}`}>
              <h2>{p.name}</h2>
              <p><span className="tile-value">{rupees(p.price)}</span> <span className="muted">a month</span></p>
              {current && <p className="status green">Your plan</p>}
              {(!current || d.online_payments) && <div>{button(p, i)}</div>}
              {before && <p className="muted small">Everything in {before.name}, plus:</p>}
              <ul className="plain">
                {ready.map((f) => <li key={f.key}>✓ {f.label}</li>)}
                {d.features.filter((f) => f.kind === "LIMIT" && f.available).map((f) => (
                  <li key={f.key}>✓ {f.label}: <strong>{Number(p.values[f.key]).toLocaleString("en-IN")}</strong></li>))}
              </ul>
              {soon.length > 0 && <><p className="muted small">Coming soon:</p>
                <ul className="plain muted small">{soon.map((f) => <li key={f.key}>{f.label}</li>)}</ul></>}
            </section>
          );
        })}
      </div>
      {choosing && (
        <Modal open onClose={() => setChoosing(null)} onSubmit={confirmChoice} busy={switchLater.isPending}
          title={{ PAY: choosing.name, RENEW: `Add months of ${choosing.name}`, UPGRADE: `Move up to ${choosing.name}`, SWITCH: `Move down to ${choosing.name}`,
            CURRENT: "", BLOCKED: "" }[choosing.action!]}
          submitLabel={choosing.action === "SWITCH" ? "Move down later" : `Pay ${rupees(total)}`}>
          {monthly && <TermSelect terms={choosing.terms} value={months} onChange={setMonths} />}
          {choosing.action === "PAY" && <p>It starts as soon as the payment goes through. It doesn't renew by itself: we'll remind you before it ends.</p>}
          {choosing.action === "RENEW" && <p>Added after {day(d.paid_until)}, so no paid days are lost.</p>}
          {choosing.action === "UPGRADE" && <p>You pay only the difference for the days left until {day(d.paid_until)}. The new plan starts as soon as
            the payment goes through; after that it is {rupees(choosing.price)} a month.</p>}
          {choosing.action === "SWITCH" && <p>You keep {nameOf(d.current_plan)} until {day(d.paid_until)}, because it's paid for. From then on it is{" "}
            {choosing.name} at {rupees(choosing.price)} a month. Nothing to pay now.</p>}
          <ErrorText error={switchLater.error} />
        </Modal>
      )}
      {asking && (
        <Modal open submitLabel="Send request" title={`Ask for the ${asking.name} plan`} onClose={() => setAsking(null)} busy={ask.isPending} onSubmit={() => ask.mutate()}>
          <p>{asking.name} is {rupees(asking.price)} a month. Nothing changes or is charged now: we'll contact you about payment first.</p>
          <TermSelect terms={asking.terms} value={months} onChange={setMonths} />
          <label>Anything we should know? (optional)
            <textarea rows={2} maxLength={1000} value={note} onChange={(e) => setNote(e.target.value)} /></label>
          <ErrorText error={ask.error} />
        </Modal>
      )}
    </div>
  );
}
