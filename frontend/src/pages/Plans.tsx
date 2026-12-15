import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api } from "../api/client";
import { day, rupees } from "../components/format";
import { ErrorText, Modal, PageHeader } from "../components/ui";

interface PlanOffer { code: string; name: string; price: string; description: string | null; values: Record<string, boolean | number> }
interface PlanRequest { id: string; from_plan: string | null; to_plan: string; status: string; decided_reason: string | null; created_at: string }
interface PlansView {
  current_plan: string | null;
  paid: boolean;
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
  const refresh = () => qc.invalidateQueries({ queryKey: ["plans"] });
  const ask = useMutation({
    mutationFn: () => api("/api/v1/showroom/plans/requests", { body: { plan_code: asking!.code, note: note.trim() || null } }),
    onSuccess: () => { setAsking(null); setNote(""); refresh(); },
  });
  const withdraw = useMutation({
    mutationFn: (id: string) => api(`/api/v1/showroom/plans/requests/${id}/withdraw`, { method: "POST" }),
    onSettled: refresh,
  });

  const d = q.data;
  if (!d) return q.isLoading ? <p className="muted">Loading…</p> : <ErrorText error={q.error} />;
  const nameOf = (code: string | null) => d.plans.find((p) => p.code === code)?.name ?? code ?? "no plan";
  const pending = d.request?.status === "PENDING" ? d.request : null;

  return (
    <div className="stack">
      <PageHeader title="Plans" />
      {d.trial_ends_at && (
        <p className="muted">{new Date(d.trial_ends_at) > new Date() ? "Your free trial runs until" : "Your free trial ended on"}{" "}
          {day(d.trial_ends_at)}{new Date(d.trial_ends_at) > new Date() ? " and includes the Advanced plan's features, with Basic's staff and message limits." : "."}{" "}
          Choose the plan you want to carry on with. It starts with your first payment.</p>
      )}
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
              {current ? <p className="status green">Your plan</p>
                : <button className={i > 0 ? "primary" : ""} disabled={!!pending} onClick={() => { ask.reset(); setAsking(p); }}>Ask for {p.name}</button>}
              {before && <p className="muted small">Everything in {before.name}, plus:</p>}
              <ul className="plain">
                {ready.map((f) => <li key={f.key}>✓ {f.label}</li>)}
                {d.features.filter((f) => f.kind === "LIMIT").map((f) => (
                  <li key={f.key}>✓ {f.label}: <strong>{Number(p.values[f.key]).toLocaleString("en-IN")}</strong></li>))}
              </ul>
              {soon.length > 0 && <><p className="muted small">Coming soon:</p>
                <ul className="plain muted small">{soon.map((f) => <li key={f.key}>{f.label}</li>)}</ul></>}
            </section>
          );
        })}
      </div>
      {asking && (
        <Modal open submitLabel="Send request" title={`Ask for the ${asking.name} plan`} onClose={() => setAsking(null)} busy={ask.isPending} onSubmit={() => ask.mutate()}>
          <p>{asking.name} is {rupees(asking.price)} a month. Nothing changes or is charged now: we'll contact you about payment first.</p>
          <label>Anything we should know? (optional)
            <textarea rows={2} maxLength={1000} value={note} onChange={(e) => setNote(e.target.value)} /></label>
          <ErrorText error={ask.error} />
        </Modal>
      )}
    </div>
  );
}
