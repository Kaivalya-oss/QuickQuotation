import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useLocation, useParams } from "react-router-dom";
import { day, rupees, titleCase, when } from "../../components/format";
import { Empty, ErrorText, Modal, PageHeader, Status, SubscriptionStatus, fromInputDateTime, toInputDateTime } from "../../components/ui";
import { A, LEGAL_FIELDS, api, type BillingView, type LegalIdentity, type ShowroomSummary } from "../api";
import { CloseShowroom } from "./CloseShowroom";
import { setupNote, usePlans } from "./Showrooms";

interface Member {
  id: string;
  email: string;
  full_name: string | null;
  role: string;
  status: string;
  invited_at: string;
  invitation_expires_at: string | null;
  joined_at: string | null;
}

interface Overview extends ShowroomSummary {
  owners: Member[];
  staff_usage: { count: number; limit: number; over_limit: boolean };
  entitlements: { plan_code: string | null; standing: string; features: Record<string, boolean>; limits: Record<string, number> };
}

interface CatalogueEntry { key: string; kind: "CORE" | "RESTRICTED" | "LIMIT"; label: string; available: boolean; default: boolean | number }

export function useEntitlements(code: string | null | undefined) {
  return useQuery({
    queryKey: ["entitlements", code],
    queryFn: () => api<{ features: Record<string, boolean | number>; catalogue: CatalogueEntry[] }>(
      `${A}/plans/${code}/entitlements`),
    enabled: !!code,
  });
}

type Tab = "overview" | "subscription" | "legal";

export function ShowroomDetail() {
  const { id = "" } = useParams();
  const location = useLocation();
  const { created, emailSent = true } = (location.state ?? {}) as { created?: string; emailSent?: boolean };
  const [tab, setTab] = useState<Tab>("overview");
  const q = useQuery({
    queryKey: ["showroom", id],
    queryFn: () => api<Overview>(`${A}/showrooms/${id}/overview`),
    // While the database is being set up, keep checking so the page moves on by itself.
    refetchInterval: (query) => ((query.state.data?.status === "PROVISIONING"
      && query.state.data.provisioning?.state !== "FAILED")
      || query.state.data?.provisioning?.state === "DELETING" ? 3000 : false),
  });
  const s = q.data;

  return (
    <div className="stack">
      <p className="small"><Link to="/showrooms">← Showrooms</Link></p>
      <ErrorText error={q.error} />
      {s && (
        <>
          <PageHeader title={s.name}><Status value={s.status} /></PageHeader>
          {created && (
            <div className={`card notice ${emailSent ? "success" : "warn-text"}`} role="status">
              {emailSent ? `Showroom created. An invitation was emailed to ${created}.`
                : `Showroom created, but the email to ${created} couldn't be sent. Use "Resend invitation" in a few minutes.`}
              {" "}{q.data?.provisioning?.held_by === "CUSTOMER" ? "It opens once the customer's database is connected."
                : "Its database is being set up meanwhile."}
            </div>
          )}
          <div className="tabs" role="tablist">
            {(["overview", "subscription", "legal"] as Tab[]).map((t) => (
              <button key={t} type="button" role="tab" aria-selected={tab === t} className={tab === t ? "on" : ""}
                onClick={() => setTab(t)}>
                {t === "overview" ? "Overview" : t === "subscription" ? "Subscription and payments" : "Legal identity"}
              </button>
            ))}
          </div>
          {tab === "overview" && <OverviewTab s={s} />}
          {tab === "subscription" && <SubscriptionTab s={s} />}
          {tab === "legal" && <LegalTab tenantId={s.id} />}
        </>
      )}
    </div>
  );
}

function useRefreshShowroom(id: string) {
  const qc = useQueryClient();
  return () => {
    qc.invalidateQueries({ queryKey: ["showroom", id] });
    qc.invalidateQueries({ queryKey: ["showrooms"] });
    qc.invalidateQueries({ queryKey: ["dashboard"] });
    qc.invalidateQueries({ queryKey: ["activity"] });
  };
}

function OverviewTab({ s }: { s: Overview }) {
  const refresh = useRefreshShowroom(s.id);
  const [suspending, setSuspending] = useState(false);
  const [inviting, setInviting] = useState(false);
  const [reason, setReason] = useState("");
  const [email, setEmail] = useState("");
  // Every plan uses the same names, so a showroom on a trial with no plan borrows them from the first plan.
  const plans = usePlans();
  const catalogue = useEntitlements(s.entitlements.plan_code ?? plans.data?.[0]?.code);
  const label = (key: string) => catalogue.data?.catalogue.find((c) => c.key === key)?.label ?? key;

  const suspend = useMutation({
    mutationFn: () => api(`${A}/showrooms/${s.id}/suspend`, { body: { reason: reason.trim() } }),
    onSuccess: () => { setSuspending(false); setReason(""); refresh(); },
  });
  const reactivate = useMutation({
    mutationFn: () => api(`${A}/showrooms/${s.id}/reactivate`, { method: "POST" }),
    onSuccess: refresh,
  });
  const retry = useMutation({
    mutationFn: () => api(`${A}/showrooms/${s.id}/database/retry`, { method: "POST" }),
    onSuccess: refresh,
  });
  const invite = useMutation({
    mutationFn: (to: string | null) => api<Member & { email_sent: boolean }>(`${A}/showrooms/${s.id}/owner-invitation`, { body: { email: to } }),
    onSuccess: () => { setInviting(false); setEmail(""); refresh(); },
  });

  const pendingOwner = s.owners.some((o) => o.status === "INVITED");
  const db = s.provisioning;
  const extras = Object.entries(s.entitlements.features).filter(([k, on]) =>
    on && catalogue.data?.catalogue.find((c) => c.key === k)?.kind === "RESTRICTED").map(([k]) => k);

  return (
    <div className="two-col">
      <div className="stack">
        <section className="card">
          <h2>Showroom</h2>
          {setupNote(s) && <p className="warn-text">{setupNote(s)}</p>}
          <dl className="facts">
            <dt>Web address name</dt><dd>{s.slug}</dd>
            <dt>Created</dt><dd>{when(s.created_at)}</dd>
            <dt>Opened</dt><dd>{s.activated_at ? when(s.activated_at) : "Not yet"}</dd>
            {s.suspended_reason && <><dt>Suspended because</dt><dd>{s.suspended_reason}</dd></>}
            <dt>Database</dt>
            <dd>
              {db ? (db.state === "AWAITING_DETAILS" ? "Waiting for details" : titleCase(db.state)) : "—"}
              {db?.held_by === "CUSTOMER" && <div className="muted small">Kept by the customer{db.host && <> at {db.host}</>}.
                Backups are theirs too.</div>}
              {db?.state === "AWAITING_DETAILS" && <div className="small">On our server, run <code>sudo qq connect-database</code>.</div>}
              {db?.state === "FAILED" && (
                <span className="muted small"> at {titleCase(db.failed_at_state ?? "")} ({db.last_error_code ?? "error"},
                  {" "}{db.attempts} attempt{db.attempts === 1 ? "" : "s"})</span>
              )}
            </dd>
          </dl>
          <div className="actions">
            {db?.state === "FAILED" && (
              <button onClick={() => retry.mutate()} disabled={retry.isPending}>
                {db.held_by === "CUSTOMER" ? "Try the database again" : "Retry database setup"}</button>
            )}
            {s.status === "SUSPENDED" ? (
              <button className="primary" onClick={() => reactivate.mutate()} disabled={reactivate.isPending}>
                Reactivate
              </button>
            ) : s.status !== "CLOSED" && (
              <button className="danger" onClick={() => setSuspending(true)}>Suspend</button>
            )}
          </div>
          <ErrorText error={retry.error || reactivate.error} />
        </section>
        {s.status === "CLOSED" && <CloseShowroom s={s} onChange={refresh} />}

        <section className="card">
          <div className="page-head">
            <h2>Owners</h2>
            {s.status !== "CLOSED" && <div className="actions">
              {pendingOwner && (
                <button onClick={() => invite.mutate(null)} disabled={invite.isPending}>Resend invitation</button>
              )}
              <button onClick={() => setInviting(true)}>Invite an Owner</button>
            </div>}
          </div>
          {invite.isSuccess && !inviting && (invite.data.email_sent
            ? <p className="success small" role="status">Invitation sent. Earlier links for that address no longer work.</p>
            : <p className="warn-text" role="alert">The email couldn't be sent. Try "Resend invitation" again in a few minutes.</p>)}
          <ErrorText error={!inviting && invite.error} />
          {s.owners.length === 0 ? <Empty>No Owner yet.</Empty> : (
            <table>
              <thead><tr><th>Owner</th><th>Status</th><th>Since</th></tr></thead>
              <tbody>
                {s.owners.map((o) => (
                  <tr key={o.id}>
                    <td>{o.full_name ?? o.email}{o.full_name && <div className="muted small">{o.email}</div>}</td>
                    <td><Status value={o.status} /></td>
                    <td className="small">
                      {o.status === "INVITED" ? `Invited ${day(o.invited_at)}, link expires ${when(o.invitation_expires_at)}`
                        : day(o.joined_at)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>
        {s.status !== "CLOSED" && <CloseShowroom s={s} onChange={refresh} />}
      </div>

      <section className="card">
        <h2>Plan and limits</h2>
        <dl className="facts">
          <dt>Plan</dt><dd>{s.entitlements.plan_code ?? "None assigned"}</dd>
          <dt>Standing</dt><dd>{titleCase(s.entitlements.standing)}</dd>
          <dt>Staff</dt>
          <dd className={s.staff_usage.over_limit ? "warn-text" : ""}>
            {s.staff_usage.count} of {s.staff_usage.limit}{s.staff_usage.over_limit && " (over the limit)"}
          </dd>
          {Object.entries(s.entitlements.limits).filter(([k]) => k !== "team.max_staff").map(([k, v]) => (
            <div key={k} className="contents"><dt>{label(k)}</dt><dd className="num">{v}</dd></div>
          ))}
        </dl>
        {s.entitlements.plan_code && (
          <>
            <h3>Extra features</h3>
            {extras.length === 0 ? <p className="muted small">None beyond the standard features.</p> : (
              <ul className="plain">{extras.map((k) => <li key={k}>✓ {label(k)}</li>)}</ul>
            )}
          </>
        )}
      </section>

      <Modal title={`Suspend ${s.name}`} open={suspending} onClose={() => setSuspending(false)} submitLabel="Suspend"
        busy={suspend.isPending} onSubmit={() => suspend.mutate()}>
        <p>Everyone in this showroom loses access straight away, until you reactivate it. Their data is kept.</p>
        <label>
          Reason (recorded in the activity log)
          <textarea value={reason} onChange={(e) => setReason(e.target.value)} required minLength={3} maxLength={500} />
        </label>
        <ErrorText error={suspend.error} />
      </Modal>

      <Modal title="Invite an Owner" open={inviting} onClose={() => setInviting(false)} submitLabel="Send invitation"
        busy={invite.isPending} onSubmit={() => invite.mutate(email.trim())}>
        <label>
          Email
          <input type="email" value={email} onChange={(e) => setEmail(e.target.value)} required />
        </label>
        <p className="muted small">If this address already has a pending invitation, the old link stops working.</p>
        <ErrorText error={invite.error} />
      </Modal>
    </div>
  );
}

// ---------- subscription and payments ----------

interface Payment {
  id: string;
  plan_code: string;
  amount: string;
  months: number;
  method: string;
  reference: string;
  paid_at: string;
  period_start: string;
  period_end: string;
  price_override_reason: string | null;
  recorded_at: string;
}

const METHODS: Record<string, string> = {
  UPI: "UPI", BANK_TRANSFER: "Bank transfer", CASH: "Cash", CHEQUE: "Cheque", CARD: "Card", OTHER: "Other",
};

function SubscriptionTab({ s }: { s: Overview }) {
  const qc = useQueryClient();
  const refreshShowroom = useRefreshShowroom(s.id);
  const plans = usePlans();
  const billing = useQuery({
    queryKey: ["payments", s.id],
    queryFn: () => api<{ subscription: BillingView | null; payments: Payment[] }>(`${A}/showrooms/${s.id}/payments`),
  });
  const refresh = () => {
    refreshShowroom();
    qc.invalidateQueries({ queryKey: ["payments", s.id] });
    qc.invalidateQueries({ queryKey: ["subscriptions"] });
  };
  const [planCode, setPlanCode] = useState("");
  const [paying, setPaying] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const [reason, setReason] = useState("");

  const currentPlan = s.subscription?.plan_code ?? null;
  const assign = useMutation({
    mutationFn: () => api(`${A}/showrooms/${s.id}/subscription`, { method: "PUT", body: { plan_code: planCode } }),
    onSuccess: () => { setPlanCode(""); refresh(); qc.invalidateQueries({ queryKey: ["entitlements"] }); },
  });
  const cancel = useMutation({
    mutationFn: () => api(`${A}/showrooms/${s.id}/subscription/cancel`, { body: { reason: reason.trim() } }),
    onSuccess: () => { setCancelling(false); setReason(""); refresh(); },
  });
  const resume = useMutation({
    mutationFn: () => api(`${A}/showrooms/${s.id}/subscription/resume`, { method: "POST" }),
    onSuccess: refresh,
  });

  const sub = billing.data?.subscription;
  const plan = plans.data?.find((p) => p.code === currentPlan);

  return (
    <div className="stack">
      <section className="card">
        <h2>Subscription</h2>
        <ErrorText error={billing.error} />
        <dl className="facts">
          <dt>Plan</dt><dd>{plan ? `${plan.name} (${plan.code}), ${rupees(plan.price)} a month` : currentPlan ?? "None assigned"}</dd>
          {sub && (
            <>
              <dt>Status</dt><dd><SubscriptionStatus status={sub.status} trialEndsAt={sub.trial_ends_at} />{sub.read_only && <span className="muted small"> · showroom is read-only</span>}</dd>
              {sub.trial_ends_at && (
                <>
                  <dt>{sub.read_only ? "Trial ended" : "Trial ends"}</dt>
                  <dd>
                    {when(sub.trial_ends_at)}
                    {sub.trial_days_left !== null && <span className="muted small"> · {sub.trial_days_left} day{sub.trial_days_left === 1 ? "" : "s"} left</span>}
                  </dd>
                </>
              )}
              <dt>Paid until</dt>
              <dd>
                {sub.due_date ? day(sub.due_date) : "No payment yet"}
                {sub.days_until_due !== null && <span className="muted small"> · {sub.days_until_due} day{sub.days_until_due === 1 ? "" : "s"} left</span>}
                {sub.days_overdue !== null && <span className="warn-text small"> · {sub.days_overdue} day{sub.days_overdue === 1 ? "" : "s"} overdue</span>}
              </dd>
              {sub.read_only_from && <><dt>Read-only from</dt><dd>{day(sub.read_only_from)}</dd></>}
              {sub.cancel_at_period_end && <><dt>Ending</dt><dd className="warn-text">Ends when the paid period does</dd></>}
              {sub.cancelled_at && <><dt>Ended</dt><dd>{when(sub.cancelled_at)}</dd></>}
            </>
          )}
        </dl>
        <div className="actions">
          {currentPlan && s.status !== "CLOSED" && <button className="primary" onClick={() => setPaying(true)}>Record payment</button>}
          {sub?.status === "ACTIVE" && !sub.cancel_at_period_end && (
            <button onClick={() => setCancelling(true)}>End at period end</button>
          )}
          {sub?.cancel_at_period_end && (
            <button onClick={() => resume.mutate()} disabled={resume.isPending}>Keep subscription going</button>
          )}
        </div>
        <ErrorText error={resume.error} />
      </section>

      <section className="card">
        <h2>{currentPlan ? "Change plan" : "Assign a plan"}</h2>
        <div className="toolbar">
          <select aria-label="Plan" value={planCode} onChange={(e) => setPlanCode(e.target.value)}>
            <option value="">Choose a plan</option>
            {plans.data?.filter((p) => p.is_active && p.code !== currentPlan).map((p) => (
              <option key={p.code} value={p.code}>{p.name} ({p.code}), {rupees(p.price)} a month</option>
            ))}
          </select>
          <button disabled={!planCode || assign.isPending} onClick={() => assign.mutate()}>
            {currentPlan ? "Change plan" : "Assign plan"}
          </button>
        </div>
        <p className="muted small">
          A plan change takes effect immediately for features and limits. It doesn't change the paid-until date; the
          next payment is charged at the new price.
        </p>
        <ErrorText error={assign.error} />
      </section>

      <section className="card">
        <h2>Payments</h2>
        {billing.data && (billing.data.payments.length === 0 ? <Empty>No payments recorded.</Empty> : (
          <table>
            <thead><tr><th>Paid</th><th>Amount</th><th>Covers</th><th>Method</th><th>Reference</th></tr></thead>
            <tbody>
              {billing.data.payments.map((p) => (
                <tr key={p.id}>
                  <td className="small">{when(p.paid_at)}</td>
                  <td className="num">
                    {rupees(p.amount)}
                    {p.price_override_reason && <div className="muted small" title={p.price_override_reason}>Custom amount: {p.price_override_reason}</div>}
                  </td>
                  <td className="small">{p.months} month{p.months === 1 ? "" : "s"} ({p.plan_code}): {day(p.period_start)} to {day(p.period_end)}</td>
                  <td>{METHODS[p.method] ?? titleCase(p.method)}</td>
                  <td className="small">{p.reference}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ))}
      </section>

      {plan && <PaymentDialog open={paying} onClose={() => setPaying(false)} tenantId={s.id} price={plan.price}
        planName={plan.name} onDone={refresh} />}

      <Modal title="End the subscription at period end" open={cancelling} onClose={() => setCancelling(false)}
        submitLabel="Schedule the end" busy={cancel.isPending} onSubmit={() => cancel.mutate()}>
        <p>The showroom keeps working until {sub?.due_date ? day(sub.due_date) : "the paid period ends"}, then becomes
          read-only, with no overdue or grace period. You can undo this until then.</p>
        <label>
          Reason
          <textarea value={reason} onChange={(e) => setReason(e.target.value)} required minLength={3} maxLength={500} />
        </label>
        <ErrorText error={cancel.error} />
      </Modal>
    </div>
  );
}

function PaymentDialog({ open, onClose, tenantId, price, planName, onDone }: {
  open: boolean; onClose: () => void; tenantId: string; price: string; planName: string; onDone: () => void;
}) {
  const [months, setMonths] = useState(1);
  const expected = (Number(price) * months).toFixed(2);
  const [amount, setAmount] = useState<string | null>(null);
  const [method, setMethod] = useState("UPI");
  const [reference, setReference] = useState("");
  const [paidAt, setPaidAt] = useState(() => toInputDateTime(new Date().toISOString()));
  const [overrideReason, setOverrideReason] = useState("");
  const shown = amount ?? expected;
  const differs = Number(shown).toFixed(2) !== expected;

  const save = useMutation({
    mutationFn: () => api(`${A}/showrooms/${tenantId}/payments`, {
      body: {
        amount: Number(shown).toFixed(2), months, method, reference: reference.trim(),
        paid_at: fromInputDateTime(paidAt), price_override_reason: differs ? overrideReason.trim() : null,
      },
    }),
    onSuccess: () => {
      setMonths(1); setAmount(null); setReference(""); setOverrideReason("");
      setPaidAt(toInputDateTime(new Date().toISOString()));
      onDone();
      onClose();
    },
  });

  return (
    <Modal title="Record a payment" open={open} onClose={onClose} submitLabel="Record payment" busy={save.isPending}
      onSubmit={() => save.mutate()}>
      <div className="stack">
        <p className="muted small">
          {planName} at {rupees(price)} a month. The subscription becomes active straight away. If it's active and not
          yet due, the months are added to the current paid-until date; otherwise they start from the payment date.
        </p>
        <div className="grid-2">
          <label>
            Months
            <input type="number" min={1} max={12} value={months}
              onChange={(e) => setMonths(Math.max(1, Math.min(12, Number(e.target.value) || 1)))} required />
          </label>
          <label>
            Amount (₹)
            <input inputMode="decimal" value={shown} onChange={(e) => setAmount(e.target.value)} required
              pattern="\d+(\.\d{1,2})?" />
          </label>
        </div>
        {differs && (
          <label>
            Why is the amount different from {rupees(expected)}?
            <input value={overrideReason} onChange={(e) => setOverrideReason(e.target.value)} required minLength={3}
              maxLength={500} />
          </label>
        )}
        <div className="grid-2">
          <label>
            Method
            <select value={method} onChange={(e) => setMethod(e.target.value)}>
              {Object.entries(METHODS).map(([m, label]) => <option key={m} value={m}>{label}</option>)}
            </select>
          </label>
          <label>
            Paid on
            <input type="datetime-local" value={paidAt} max={toInputDateTime(new Date().toISOString())}
              onChange={(e) => setPaidAt(e.target.value)} required />
          </label>
        </div>
        <label>
          Reference (UTR, cheque or receipt number)
          <input value={reference} onChange={(e) => setReference(e.target.value)} required minLength={3} maxLength={100} />
        </label>
        <ErrorText error={save.error} />
      </div>
    </Modal>
  );
}

// ---------- legal identity ----------

function LegalTab({ tenantId }: { tenantId: string }) {
  const qc = useQueryClient();
  const q = useQuery({
    queryKey: ["legal", tenantId],
    queryFn: () => api<LegalIdentity | null>(`${A}/showrooms/${tenantId}/legal-identity`),
  });
  const [editing, setEditing] = useState(false);
  const identity = q.data;

  return (
    <section className="card">
      <div className="page-head">
        <h2>Legal identity</h2>
        <div className="actions"><button onClick={() => setEditing(true)}>{identity ? "Edit" : "Set legal identity"}</button></div>
      </div>
      <p className="muted small">Printed on every quotation. Owners can ask for changes; you approve them under Legal
        requests, or set the details here directly.</p>
      <ErrorText error={q.error} />
      {q.isSuccess && (identity ? (
        <dl className="facts">
          {LEGAL_FIELDS.map((f) => <div key={f.key} className="contents"><dt>{f.label}</dt><dd>{identity[f.key] || "—"}</dd></div>)}
          <dt>Verified</dt><dd>{when(identity.verified_at)}</dd>
        </dl>
      ) : <Empty>Not set yet.</Empty>)}
      {editing && (
        <LegalForm initial={identity ?? null} tenantId={tenantId} onClose={() => setEditing(false)}
          onSaved={() => { qc.invalidateQueries({ queryKey: ["legal", tenantId] }); qc.invalidateQueries({ queryKey: ["activity"] }); }} />
      )}
    </section>
  );
}

function LegalForm({ initial, tenantId, onClose, onSaved }: {
  initial: LegalIdentity | null; tenantId: string; onClose: () => void; onSaved: () => void;
}) {
  const [values, setValues] = useState<Record<string, string>>(() =>
    Object.fromEntries(LEGAL_FIELDS.map((f) => [f.key, (initial?.[f.key] as string | null) ?? ""])));
  const save = useMutation({
    mutationFn: () => api(`${A}/showrooms/${tenantId}/legal-identity`, {
      method: "PUT",
      body: Object.fromEntries(LEGAL_FIELDS.map((f) => [f.key, values[f.key].trim() || null])),
    }),
    onSuccess: () => { onSaved(); onClose(); },
  });
  const fieldErrors = fieldMessages(save.error);

  return (
    <Modal title="Legal identity" open onClose={onClose} busy={save.isPending} onSubmit={() => save.mutate()} wide>
      <div className="grid-2">
        {LEGAL_FIELDS.map((f) => (
          <label key={f.key}>
            {f.label}{!f.required && <span className="muted small"> (optional)</span>}
            <input value={values[f.key]} required={f.required}
              onChange={(e) => setValues({ ...values, [f.key]: f.key === "gstin" ? e.target.value.toUpperCase() : e.target.value })} />
            {fieldErrors[f.key] && <span className="error small">{fieldErrors[f.key]}</span>}
          </label>
        ))}
      </div>
      <ErrorText error={save.error} fields={false} />
    </Modal>
  );
}

/** Field-level messages from a 422 response's details. */
export function fieldMessages(error: unknown): Record<string, string> {
  const details = (error as { details?: unknown } | null)?.details;
  const out: Record<string, string> = {};
  if (Array.isArray(details)) {
    for (const d of details as { loc?: unknown[]; msg?: string }[]) {
      const key = d.loc?.[d.loc.length - 1];
      if (typeof key === "string" && d.msg) out[key] = d.msg.replace(/^Value error, /, "");
    }
  }
  return out;
}
