import { useQuery } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api } from "../api/client";
import { useAuth } from "../auth/AuthContext";
import { rupees } from "../components/format";
import { Empty, ErrorText, PageHeader, Status } from "../components/ui";
import { AgeingSection, DemandSection, DiscountSection, ForecastSection } from "./SalesInsights";

export interface Locked { included: false; unlocked_by: string | null }

export interface QuietLeads {
  included: boolean;
  unlocked_by?: string | null;
  days: number;
  count?: number;
  open_quotation_value?: string;
  open_quotations?: number;
  escalation_days?: { HEAD_OF_SALES: number; OWNER: number };
  leads?: { id: string; customer: { name: string; phone: string }; status: string; assigned_to: string | null; days_quiet: number }[];
  by_person?: { membership_id: string | null; name: string | null; quiet: number; never_contacted: number; longest_days: number }[];
}

interface Outcomes { leads: number; booked: number; lost: number; open: number; conversion: number | null }
interface Funnel extends Outcomes {
  included: true;
  previous: Outcomes;
  stages: { stage: string; reached: number; share: number | null; lost_here: number }[];
  sources: (Outcomes & { source: string | null })[];
}
interface Comparison {
  included: true;
  showroom: Outcomes;
  rows: (Outcomes & { membership_id: string; name: string; active: boolean; previous_conversion: number | null;
    quotations_issued: number; quotations_accepted: number; acceptance: number | null;
    median_minutes: number | null; follow_ups_due: number; on_time_share: number | null })[];
}

interface ResponseRow { leads: number; contacted: number; median_minutes: number | null; within_day: number | null; waiting: number; lost_uncontacted: number }
interface ResponseTime extends ResponseRow {
  included: true;
  previous_median_minutes: number | null;
  speeds: (Outcomes & { speed: string; share: number | null })[];
  rows: (ResponseRow & { membership_id: string | null; name: string | null })[];
}
interface Results { due: number; on_time: number; late: number; not_done: number; on_time_share: number | null; judged: number; led_on: number; led_on_share: number | null }
interface FollowUpResults extends Results {
  included: true;
  previous: { on_time_share: number | null; led_on_share: number | null };
  types: (Results & { type: string })[];
  rows: (Results & { membership_id: string | null; name: string | null })[];
}

export const pct = (v: number | null) => (v === null ? "—" : `${v}%`);
export const days = (n: number) => `${n} day${n === 1 ? "" : "s"}`;
const wait = (minutes: number | null) => {
  if (minutes === null) return "—";
  if (minutes < 60) return `${minutes} min`;
  if (minutes < 48 * 60) return `${Math.round(minutes / 60)} h`;
  return days(Math.round(minutes / 1440));
};
const SPEED_LABEL: Record<string, string> = { HOUR: "Within an hour", DAY: "1 to 24 hours", THREE_DAYS: "1 to 3 days", LATER: "After 3 days", NONE: "Not contacted" };
const TYPE_LABEL: Record<string, string> = { CALL: "Calls", VISIT: "Visits", WHATSAPP: "WhatsApp", EMAIL: "Emails" };
const STAGE_LABEL: Record<string, string> = { NEW: "All new leads", CONTACTED: "Contacted", TEST_RIDE: "Test ride", BOOKED: "Booked" };

export const useQuietLeads = (n = 2, enabled = true) =>
  useQuery({ queryKey: ["quiet-leads", n], queryFn: () => api<QuietLeads>(`/api/v1/insights/quiet-leads?days=${n}`), enabled });

/** What a feature would show, and which plan has it. Only Owners can change the plan, so only they get the button. */
export function Upsell({ plan, children }: { plan: string | null | undefined; children: ReactNode }) {
  const owner = useAuth().session?.active_tenant?.role === "OWNER";
  return (
    <div className="upsell">
      <div>{children}</div>
      {owner ? <Link className="button primary" to="/plans">{plan ? `Get it with ${plan}` : "See plans"}</Link>
        : <p className="muted small">{plan ? `Included in the ${plan} plan. Ask your showroom's Owner.` : "Not in your plan."}</p>}
    </div>
  );
}

export function QuietHeadline({ q }: { q: QuietLeads }) {
  const n = q.count ?? 0;
  return (
    <>
      <strong>{n === 1 ? "1 lead has gone quiet." : `${n} leads have gone quiet.`}</strong>{" "}
      Nobody has done anything on {n === 1 ? "it" : "them"} for {days(q.days)} or more, and nothing is planned.
      {!!q.open_quotations && <> {q.open_quotations === 1 ? "One has an open quotation" : `${q.open_quotations} have open quotations`} worth{" "}
        <strong>{rupees(q.open_quotation_value)}</strong>.</>}
    </>
  );
}

export function Insights() {
  const role = useAuth().session?.active_tenant?.role;
  const manager = role === "OWNER" || role === "HEAD_OF_SALES";
  const [period, setPeriod] = useState(90);
  return (
    <div className="stack">
      <PageHeader title="Insights" />
      <QuietSection />
      {manager && (
        <>
          <ForecastSection />
          <DemandSection />
          <AgeingSection />
          <div className="toolbar">
            <label>Period
              <select value={period} onChange={(e) => setPeriod(Number(e.target.value))}>
                <option value={30}>the last 30 days</option>
                <option value={90}>the last 90 days</option>
                <option value={365}>the last 12 months</option>
              </select>
            </label>
          </div>
          <ComparisonSection period={period} />
          <FunnelSection period={period} />
          {role === "OWNER" && <DiscountSection period={period} />}
          <ResponseSection period={period} />
          <FollowUpSection period={period} />
        </>
      )}
    </div>
  );
}

function QuietSection() {
  const navigate = useNavigate();
  const [n, setN] = useState(2);
  const q = useQuietLeads(n);
  const d = q.data;
  return (
    <section className="card">
      <div className="page-head">
        <h2>Leads gone quiet</h2>
        <label className="inline">No activity for
          <select value={n} onChange={(e) => setN(Number(e.target.value))}>
            {[1, 2, 3, 7, 14].map((x) => <option key={x} value={x}>{days(x)}</option>)}
          </select>
        </label>
      </div>
      {d?.escalation_days && <p className="muted small">If nobody acts on a quiet lead, the Head of Sales is told after{" "}
        {days(d.escalation_days.HEAD_OF_SALES)} and the Owner after {days(d.escalation_days.OWNER)}. The lead stays with the same person.</p>}
      <ErrorText error={q.error} />
      {!d ? <p className="muted">{q.isLoading ? "Loading…" : ""}</p> : !d.included ? (
        <Upsell plan={d.unlocked_by}>
          {d.count ? <p><QuietHeadline q={d} /></p> : null}
          <p className="muted">See who they are, who should call them and how long they've waited, and get an alert every morning.</p>
        </Upsell>
      ) : d.count === 0 ? <Empty>No quiet leads. Everyone is being followed up.</Empty> : (
        <div className="stack">
          <p><QuietHeadline q={d} /></p>
          {d.by_person && (
            <table>
              <thead><tr><th>Salesperson</th><th className="num">Quiet leads</th><th className="num">Never contacted</th><th className="num">Longest wait</th></tr></thead>
              <tbody>{d.by_person.map((p) => (
                <tr key={p.membership_id ?? "none"}><td>{p.name ?? <span className="warn-text">Unassigned</span>}</td>
                  <td className="num">{p.quiet}</td><td className="num">{p.never_contacted}</td><td className="num">{days(p.longest_days)}</td></tr>
              ))}</tbody>
            </table>
          )}
          <table>
            <thead><tr><th>Customer</th><th>Status</th><th>Assigned to</th><th className="num">Quiet for</th></tr></thead>
            <tbody>{d.leads?.map((l) => (
              <tr key={l.id} className="clickable" onClick={() => navigate(`/leads/${l.id}`)}>
                <td><Link to={`/leads/${l.id}`} onClick={(e) => e.stopPropagation()}>{l.customer.name}</Link><span className="muted small"> · {l.customer.phone}</span></td>
                <td><Status value={l.status} /></td>
                <td>{l.assigned_to ?? <span className="warn-text">Unassigned</span>}</td>
                <td className="num">{days(l.days_quiet)}</td>
              </tr>
            ))}</tbody>
          </table>
          {(d.count ?? 0) > (d.leads?.length ?? 0) && <p className="muted small">Showing the {d.leads?.length} longest waits.</p>}
        </div>
      )}
    </section>
  );
}

const isoDay = (d: Date) => new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Kolkata" }).format(d);
export const range = (period: number) =>
  `from=${isoDay(new Date(Date.now() - (period - 1) * 86_400_000))}&to=${isoDay(new Date())}`;

function Change({ now, before }: { now: number | null; before: number | null }) {
  if (now === null || before === null) return null;
  const diff = Math.round((now - before) * 10) / 10;
  if (!diff) return <span className="muted small"> same as before</span>;
  return <span className={`small ${diff > 0 ? "good-text" : "warn-text"}`}> {diff > 0 ? "▲" : "▼"} {Math.abs(diff)} points</span>;
}

function FunnelSection({ period }: { period: number }) {
  const q = useQuery({ queryKey: ["funnel", period], queryFn: () => api<Funnel | Locked>(`/api/v1/insights/funnel?${range(period)}`) });
  const d = q.data;
  const worst = d?.included ? d.stages.reduce((a, b) => (b.lost_here > a.lost_here ? b : a)) : null;
  return (
    <section className="card">
      <h2>Where leads are lost</h2>
      <p className="muted small">Leads created in this period.</p>
      <ErrorText error={q.error} />
      {!d ? <p className="muted">{q.isLoading ? "Loading…" : ""}</p> : !d.included ? (
        <Upsell plan={d.unlocked_by}>
          <p className="muted">Follow every lead from first contact to booking. See at which step customers walk away, and which sources bring buyers.</p>
        </Upsell>
      ) : d.leads === 0 ? <Empty>No leads were created in this period.</Empty> : (
        <div className="stack">
          <p><strong>{pct(d.conversion)}</strong> of leads booked ({d.booked} of {d.leads}).
            <Change now={d.conversion} before={d.previous.conversion} />
            {worst && worst.lost_here > 0 && <> Most are lost at <strong>{worst.stage === "NEW" ? "the start, before any contact" : STAGE_LABEL[worst.stage].toLowerCase()}</strong>.</>}</p>
          <ol className="funnel">
            {d.stages.map((s) => (
              <li key={s.stage} title={`${STAGE_LABEL[s.stage]}: ${s.reached} leads (${pct(s.share)}), ${s.lost_here} lost here`}>
                <span>{STAGE_LABEL[s.stage]}</span>
                <span className="funnel-track"><span className="funnel-bar" style={{ width: `${s.share ?? 0}%` }} /></span>
                <span className="num"><strong>{s.reached}</strong> <span className="muted small">{pct(s.share)}</span></span>
                <span className="small muted">{s.lost_here ? `${s.lost_here} lost here` : ""}</span>
              </li>
            ))}
          </ol>
          <h3>By source</h3>
          <table>
            <thead><tr><th>Source</th><th className="num">Leads</th><th className="num">Booked</th><th className="num">Lost</th><th className="num">Conversion</th></tr></thead>
            <tbody>{d.sources.map((s) => (
              <tr key={s.source ?? ""}><td>{s.source ?? <span className="muted">Not recorded</span>}</td><td className="num">{s.leads}</td>
                <td className="num">{s.booked}</td><td className="num">{s.lost}</td><td className="num">{pct(s.conversion)}</td></tr>
            ))}</tbody>
          </table>
        </div>
      )}
    </section>
  );
}

function ComparisonSection({ period }: { period: number }) {
  const q = useQuery({ queryKey: ["team-comparison", period],
    queryFn: () => api<Comparison | Locked>(`/api/v1/insights/team-comparison?${range(period)}`) });
  const d = q.data;
  // Bars run to the best result, so small differences stay visible.
  const top = d?.included ? Math.max(1, d.showroom.conversion ?? 0, ...d.rows.map((r) => r.conversion ?? 0)) : 1;
  const average = d?.included && d.showroom.conversion !== null ? (100 * d.showroom.conversion) / top : null;
  return (
    <section className="card">
      <h2>Salesperson performance</h2>
      <ErrorText error={q.error} />
      {!d ? <p className="muted">{q.isLoading ? "Loading…" : ""}</p> : !d.included ? (
        <Upsell plan={d.unlocked_by}>
          <p className="muted">See which salesperson turns the most leads into bookings, who is improving, and who needs help.</p>
        </Upsell>
      ) : d.rows.length === 0 ? <Empty>No salespeople yet.</Empty> : (
        <div className="stack">
          <p>Share of leads each person turned into bookings.{average !== null &&
            <span className="muted"> The dashed line is the showroom average, {pct(d.showroom.conversion)}.</span>}</p>
          <ol className="funnel">
            {d.rows.map((r) => (
              <li key={r.membership_id} title={`${r.name}: ${r.booked} of ${r.leads} leads booked`}>
                <span>{r.name}</span>
                <span className="funnel-track">
                  {!!r.conversion && <span className="funnel-bar" style={{ width: `${(100 * r.conversion) / top}%` }} />}
                  {average !== null && <span className="average-line" style={{ left: `${average}%` }} />}
                </span>
                <span className="num"><strong>{pct(r.conversion)}</strong></span>
                <span className="small muted">{r.leads ? `${r.booked} of ${r.leads}` : "no leads"}</span>
              </li>
            ))}
          </ol>
          <table>
            <thead><tr><th>Name</th><th className="num">Leads</th><th className="num">Booked</th><th className="num">Lost</th><th className="num">Conversion</th>
              <th className="num">First contact</th><th className="num">Follow-ups on time</th>
              <th className="num">Quotations issued</th><th className="num">Accepted</th></tr></thead>
            <tbody>
              {d.rows.map((r) => (
                <tr key={r.membership_id}>
                  <td>{r.name}{!r.active && <span className="muted small"> (former)</span>}</td>
                  <td className="num">{r.leads}</td><td className="num">{r.booked}</td><td className="num">{r.lost}</td>
                  <td className="num"><strong>{pct(r.conversion)}</strong><Change now={r.conversion} before={r.previous_conversion} /></td>
                  <td className="num">{wait(r.median_minutes)}</td>
                  <td className="num">{pct(r.on_time_share)}{r.follow_ups_due > 0 && <span className="muted small"> · of {r.follow_ups_due}</span>}</td>
                  <td className="num">{r.quotations_issued}</td>
                  <td className="num">{r.quotations_accepted}{r.acceptance !== null && <span className="muted small"> · {pct(r.acceptance)}</span>}</td>
                </tr>
              ))}
              <tr><td className="muted">Showroom</td><td className="num">{d.showroom.leads}</td><td className="num">{d.showroom.booked}</td>
                <td className="num">{d.showroom.lost}</td><td className="num"><strong>{pct(d.showroom.conversion)}</strong></td><td /><td /><td /><td /></tr>
            </tbody>
          </table>
          <p className="muted small">Leads count for whoever they're assigned to now. With only a few leads, a percentage says little.
            ▲▼ compares with the period before. First contact is the typical wait of a new lead. Only Owners and Heads of Sales see this.</p>
        </div>
      )}
    </section>
  );
}

function ResponseSection({ period }: { period: number }) {
  const q = useQuery({ queryKey: ["response-time", period],
    queryFn: () => api<ResponseTime | Locked>(`/api/v1/insights/response-time?${range(period)}`) });
  const d = q.data;
  return (
    <section className="card">
      <h2>How fast new leads are contacted</h2>
      <ErrorText error={q.error} />
      {!d ? <p className="muted">{q.isLoading ? "Loading…" : ""}</p> : !d.included ? (
        <Upsell plan={d.unlocked_by}>
          <p className="muted">See how long new customers wait for a first call, who is slow to answer, and how many book when they're called quickly.</p>
        </Upsell>
      ) : d.leads === 0 ? <Empty>No leads were created in this period.</Empty> : (
        <div className="stack">
          <p>{d.median_minutes === null ? "No new lead has been contacted yet." : <>New leads typically wait <strong>{wait(d.median_minutes)}</strong> for first contact.</>}
            {d.median_minutes !== null && d.previous_median_minutes !== null &&
              <span className="muted small"> It was {wait(d.previous_median_minutes)} in the period before.</span>}
            {d.waiting > 0 && <> <strong>{d.waiting}</strong> {d.waiting === 1 ? "is" : "are"} still waiting.</>}</p>
          <table>
            <thead><tr><th>First contact</th><th className="num">Leads</th><th className="num">Share</th><th className="num">Booked</th><th className="num">Conversion</th></tr></thead>
            <tbody>{d.speeds.map((s) => (
              <tr key={s.speed}><td>{SPEED_LABEL[s.speed]}</td><td className="num">{s.leads}</td><td className="num">{pct(s.share)}</td>
                <td className="num">{s.booked}</td><td className="num"><strong>{pct(s.conversion)}</strong></td></tr>
            ))}</tbody>
          </table>
          <table>
            <thead><tr><th>Name</th><th className="num">Leads</th><th className="num">Typical wait</th><th className="num">Within a day</th><th className="num">Still waiting</th><th className="num">Lost without contact</th></tr></thead>
            <tbody>{d.rows.map((r) => (
              <tr key={r.membership_id ?? "none"}><td>{r.name ?? <span className="warn-text">Unassigned</span>}</td><td className="num">{r.leads}</td>
                <td className="num"><strong>{wait(r.median_minutes)}</strong></td><td className="num">{pct(r.within_day)}</td>
                <td className="num">{r.waiting}</td><td className="num">{r.lost_uncontacted}</td></tr>
            ))}</tbody>
          </table>
          <p className="muted small">Counted from adding the lead until a follow-up or test ride is completed, or the lead is marked contacted.
            Nights and closed days count too. Half of the contacted leads waited less than the typical wait, half waited longer.</p>
        </div>
      )}
    </section>
  );
}

function FollowUpSection({ period }: { period: number }) {
  const q = useQuery({ queryKey: ["follow-up-results", period],
    queryFn: () => api<FollowUpResults | Locked>(`/api/v1/insights/follow-up-results?${range(period)}`) });
  const d = q.data;
  const row = (r: Results) => (
    <><td className="num">{r.due}</td><td className="num">{r.on_time}<span className="muted small"> · {pct(r.on_time_share)}</span></td>
      <td className="num">{r.late}</td><td className="num">{r.not_done}</td>
      <td className="num"><strong>{pct(r.led_on_share)}</strong>{r.judged > 0 && <span className="muted small"> · {r.led_on} of {r.judged}</span>}</td></>
  );
  const head = (first: string) => (
    <thead><tr><th>{first}</th><th className="num">Due</th><th className="num">Done on the day</th><th className="num">Done late</th>
      <th className="num">Not done</th><th className="num">Lead moved forward</th></tr></thead>
  );
  return (
    <section className="card">
      <h2>Do follow-ups work?</h2>
      <ErrorText error={q.error} />
      {!d ? <p className="muted">{q.isLoading ? "Loading…" : ""}</p> : !d.included ? (
        <Upsell plan={d.unlocked_by}>
          <p className="muted">See who does their follow-ups on time, and whether calls, visits or messages move customers closer to booking.</p>
        </Upsell>
      ) : d.due === 0 ? <Empty>No follow-ups were due in this period.</Empty> : (
        <div className="stack">
          <p><strong>{pct(d.on_time_share)}</strong> of follow-ups were done on their day.
            <Change now={d.on_time_share} before={d.previous.on_time_share} />
            {d.led_on_share !== null && <> After <strong>{pct(d.led_on_share)}</strong> of those done, the lead moved forward within a week.
              <Change now={d.led_on_share} before={d.previous.led_on_share} /></>}</p>
          <table>{head("Type")}<tbody>{d.types.map((t) => <tr key={t.type}><td>{TYPE_LABEL[t.type] ?? t.type}</td>{row(t)}</tr>)}</tbody></table>
          <table>{head("Name")}<tbody>{d.rows.map((r) => (
            <tr key={r.membership_id ?? "none"}><td>{r.name ?? <span className="warn-text">Unassigned</span>}</td>{row(r)}</tr>))}</tbody></table>
          <p className="muted small">"Moved forward" counts only follow-ups done at least a week ago. It shows what happened next, not that the follow-up caused it.
            Cancelled and rescheduled follow-ups aren't counted.</p>
        </div>
      )}
    </section>
  );
}
