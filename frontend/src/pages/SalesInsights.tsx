import { useQuery } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import { api } from "../api/client";
import { Empty, ErrorText, Status } from "../components/ui";
import { Upsell, days, pct, range, type Locked } from "./Insights";

/* Expected bookings, demand against stock, discounts against results, ageing stock (all Advanced). */

interface Forecast { included: true; month: string; booked: number; likely: number | null; expected: number | null; open_customers: number; last_month: number; history: number; history_needed: number }
interface DemandStock { included: true; days: number; more: number; rows: { variant_id: string; vehicle: string; quoted: number; available: number; flag: "NONE_LEFT" | "RUNNING_OUT" | "OVERSTOCKED" | null }[] }
interface DiscountResult { issued: number; accepted: number; waiting: number; acceptance: number | null }
interface Discounts extends DiscountResult { included: true; bands: (DiscountResult & { band: string })[] }
interface Ageing {
  included: true; units: number; missing: number; ages: { age: string; units: number }[];
  oldest: { id: string; vehicle: string; chassis_number: string; colour: string | null; status: string; days: number }[];
}

const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

/** The card, its loading and error states, and the offer to upgrade where the plan doesn't include it. */
function View<T extends { included: true }>({ path, title, pitch, children }:
  { path: string; title: string; pitch: string; children: (d: T) => ReactNode }) {
  const q = useQuery({ queryKey: ["insights", path], queryFn: () => api<T | Locked>(`/api/v1/insights/${path}`) });
  return (
    <section className="card">
      <h2>{title}</h2>
      <ErrorText error={q.error} />
      {!q.data ? <p className="muted">{q.isLoading ? "Loading…" : ""}</p>
        : !q.data.included ? <Upsell plan={q.data.unlocked_by}><p className="muted">{pitch}</p></Upsell>
          : <div className="stack">{children(q.data)}</div>}
    </section>
  );
}

export function ForecastSection() {
  return (
    <View<Forecast> path="booking-forecast" title="Expected bookings this month"
      pitch="See how many bookings to expect by the end of the month, from the quotations still open.">
      {(d) => (
        <>
          <p><strong className="headline">{d.expected === null ? d.booked : `About ${d.expected}`}</strong>{" "}
            {d.expected === null ? "booked so far" : "bookings"} <span className="muted">· last month: {d.last_month}</span></p>
          {d.likely !== null && d.expected !== null && d.expected > 0 && (
            <>
              <div className="split-bar" role="img" aria-label={`${d.booked} booked so far, ${d.likely} likely`}>
                {d.booked > 0 && <span className="fill-1" style={{ flexGrow: d.booked }} title={`Booked so far: ${d.booked}`} />}
                {d.likely > 0 && <span className="fill-soft" style={{ flexGrow: d.likely }} title={`Likely: ${d.likely}`} />}
              </div>
              <p className="legend small">
                <span><i className="fill-1" /> Booked so far <strong>{d.booked}</strong></span>
                <span><i className="fill-soft" /> Likely <strong>{d.likely}</strong>, from {plural(d.open_customers, "customer")} with an open quotation</span>
              </p>
            </>
          )}
          <p className="muted small">{d.likely === null
            ? `An estimate appears once there are ${d.history_needed} quotations more than a month old to learn from. There ${d.history === 1 ? "is" : "are"} ${d.history} so far.`
            : "An estimate, from how your earlier quotations turned out. New quotations made later this month aren't included."}</p>
        </>
      )}
    </View>
  );
}

const FLAG = {
  NONE_LEFT: { text: "None in stock", tone: "red" }, RUNNING_OUT: { text: "Running out", tone: "amber" },
  OVERSTOCKED: { text: "Overstocked", tone: "blue" },
} as const;

export function DemandSection() {
  return (
    <View<DemandStock> path="demand-stock" title="Demand and stock"
      pitch="See which vehicles customers ask for but are running out, and which ones sit unsold.">
      {(d) => {
        const top = Math.max(1, ...d.rows.flatMap((r) => [r.quoted, r.available]));
        const bar = (n: number, fill: string, label: string) => (
          <span className="pair-bar" title={`${label}: ${n}`}>
            <span className="funnel-track"><span className={`funnel-bar ${fill}`} style={{ width: `${(100 * n) / top}%`, minWidth: n ? 2 : 0 }} /></span>
            <span className="num small">{n}</span>
          </span>
        );
        return d.rows.length === 0 ? <Empty>No vehicles quoted in the last {d.days} days, and none in stock.</Empty> : (
          <>
            <p className="legend small"><span><i className="fill-1" /> Customers quoted, last {d.days} days</span>
              <span><i className="fill-2" /> Units available now</span></p>
            <ul className="pair-list">
              {d.rows.map((r) => (
                <li key={r.variant_id}>
                  <span>{r.vehicle}</span>
                  <span>{bar(r.quoted, "fill-1", "Customers quoted")}{bar(r.available, "fill-2", "Units available")}</span>
                  <span>{r.flag && <span className={`status ${FLAG[r.flag].tone}`}>{FLAG[r.flag].text}</span>}</span>
                </li>
              ))}
            </ul>
            {d.more > 0 && <p className="muted small">{plural(d.more, "more vehicle")} with little demand and nothing to act on.</p>}
            <p className="muted small">"Running out": less than a month's bookings left. "Overstocked": more than three months' worth.
              Mark units sold in <Link to="/vehicles">Vehicles</Link> to keep this right.</p>
          </>
        );
      }}
    </View>
  );
}

const BAND: Record<string, string> = { NONE: "No discount", UP_TO_2000: "Up to ₹2,000", UP_TO_5000: "₹2,001 to ₹5,000", OVER_5000: "Over ₹5,000" };

export function DiscountSection({ period }: { period: number }) {
  return (
    <View<Discounts> path={`discount-results?${range(period)}`} title="Discounts and results"
      pitch="See whether bigger discounts really bring more bookings, or only cost you money.">
      {(d) => d.issued === 0 ? <Empty>No quotations were issued in this period.</Empty> : (
        <>
          <p>Share of quotations accepted, by the discount you gave. Only Owners see this.</p>
          <ol className="funnel">
            {d.bands.map((b) => (
              <li key={b.band} title={`${BAND[b.band]}: ${b.accepted} of ${b.issued} accepted, ${b.waiting} still waiting`}>
                <span>{BAND[b.band]}</span>
                <span className="funnel-track">{b.accepted > 0 && <span className="funnel-bar" style={{ width: `${b.acceptance}%` }} />}</span>
                <span className="num"><strong>{pct(b.acceptance)}</strong></span>
                <span className="small muted">{b.issued ? `${b.accepted} of ${b.issued}` : "none"}</span>
              </li>
            ))}
          </ol>
          <p className="muted small">{d.waiting > 0 && `${plural(d.waiting, "quotation")} still waiting for an answer ${d.waiting === 1 ? "counts" : "count"} as not accepted. `}
            Offers and company discount count; government discount doesn't. Discounts are often given to customers who hesitate, and with few quotations a percentage says little.</p>
        </>
      )}
    </View>
  );
}

const AGE: Record<string, { text: string; tag?: string; tone?: string }> = {
  DAYS_30: { text: "0 to 30 days" }, DAYS_60: { text: "31 to 60 days" },
  DAYS_90: { text: "61 to 90 days", tag: "Watch", tone: "amber" }, OVER_90: { text: "Over 90 days", tag: "Stuck", tone: "red" },
};

export function AgeingSection() {
  return (
    <View<Ageing> path="stock-ageing" title="Ageing stock"
      pitch="See which vehicles have stood in the showroom too long and tie up your money.">
      {(d) => {
        const top = Math.max(1, ...d.ages.map((a) => a.units));
        return d.units === 0 ? <Empty>No unsold units in stock.</Empty> : (
          <>
            {d.missing > 0 && <p><strong>{plural(d.missing, "unit")}</strong> without an arrival date {d.missing === 1 ? "isn't" : "aren't"} counted
              below. Add the date in <Link to="/vehicles">Vehicles</Link>, under Inventory.</p>}
            {d.missing < d.units && (
              <>
                <ol className="funnel">
                  {d.ages.map((a) => (
                    <li key={a.age} title={`${AGE[a.age].text}: ${plural(a.units, "unit")}`}>
                      <span>{AGE[a.age].text}</span>
                      <span className="funnel-track">{a.units > 0 && <span className="funnel-bar" style={{ width: `${(100 * a.units) / top}%` }} />}</span>
                      <span className="num"><strong>{a.units}</strong></span>
                      <span>{a.units > 0 && AGE[a.age].tag && <span className={`status ${AGE[a.age].tone}`}>{AGE[a.age].tag}</span>}</span>
                    </li>
                  ))}
                </ol>
                <h3>Oldest units</h3>
                <table>
                  <thead><tr><th>Vehicle</th><th>Chassis</th><th>Colour</th><th>Status</th><th className="num">In stock for</th></tr></thead>
                  <tbody>{d.oldest.map((u) => (
                    <tr key={u.id}><td>{u.vehicle}</td><td>{u.chassis_number}</td><td>{u.colour ?? "—"}</td>
                      <td><Status value={u.status} /></td><td className="num"><strong>{days(u.days)}</strong></td></tr>
                  ))}</tbody>
                </table>
              </>
            )}
          </>
        );
      }}
    </View>
  );
}
