import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { api } from "../api/client";
import { useAuth, type Role } from "../auth/AuthContext";
import { roleLabel, rupees, titleCase } from "../components/format";
import { QuietHeadline, useQuietLeads } from "./Insights";

interface Overview {
  period: { from: string; to: string; months: number };
  counts: Record<string, number>;
  quotations_by_status: Record<string, number>;
  leads_by_status: Record<string, number>;
  trend: { month: string; quotations: number; accepted: number }[];
  team?: { membership_id: string; name: string; role: string; quotations_created: number; quotations_accepted: number;
    open_leads: number; follow_ups_completed: number; follow_ups_overdue: number }[];
  financials?: { basis: string; accepted_quotation_value: string; accepted_discount_total: string;
    accepted_count: number; average_issued_quotation_value: string };
}

const COUNT_LABELS: Record<string, string> = {
  quotations: "Quotations (period)", open_leads: "Open leads", follow_ups_due_today: "Follow-ups due today",
  follow_ups_overdue: "Overdue follow-ups", upcoming_test_rides: "Upcoming test rides", customers: "Customers",
};

export function Dashboard() {
  const { session } = useAuth();
  const { data, isLoading, error } = useQuery({
    queryKey: ["dashboard"],
    queryFn: () => api<Overview>("/api/v1/dashboard/overview?months=6"),
  });
  const quiet = useQuietLeads();
  if (isLoading) return <p className="muted">Loading…</p>;
  if (error || !data) return <p className="error">Couldn't load the dashboard.</p>;
  const peak = Math.max(1, ...data.trend.map((t) => t.quotations));

  return (
    <div className="stack">
      <header className="page-head">
        <h1>Good to see you{session?.user.full_name ? `, ${session.user.full_name.split(" ")[0]}` : ""}</h1>
        <span className="muted">Last {data.period.months} months</span>
      </header>

      <section className="tiles">
        {Object.entries(COUNT_LABELS).map(([key, label]) => (
          <div key={key} className={`tile${key === "follow_ups_overdue" && data.counts[key] ? " warn" : ""}`}>
            <span className="tile-value">{data.counts[key] ?? 0}</span>
            <span className="tile-label">{label}</span>
          </div>
        ))}
      </section>

      {!!quiet.data?.count && (
        <div className="card notice warn" role="status">
          <span><QuietHeadline q={quiet.data} /></span>
          <Link to="/insights" style={{ whiteSpace: "nowrap" }}>{quiet.data.included ? "See who" : "Find out more"}</Link>
        </div>
      )}

      {data.financials && (
        <section className="card">
          <h2>Quotation values</h2>
          <p className="muted small">{data.financials.basis}.</p>
          <div className="tiles">
            <div className="tile"><span className="tile-value">{rupees(data.financials.accepted_quotation_value)}</span>
              <span className="tile-label">Accepted ({data.financials.accepted_count})</span></div>
            <div className="tile"><span className="tile-value">{rupees(data.financials.average_issued_quotation_value)}</span>
              <span className="tile-label">Average issued quotation</span></div>
            <div className="tile"><span className="tile-value">{rupees(data.financials.accepted_discount_total)}</span>
              <span className="tile-label">Discounts on accepted</span></div>
          </div>
        </section>
      )}

      <div className="two-col">
        <section className="card">
          <h2>Quotations per month</h2>
          <div className="bars" role="img" aria-label="Quotations created and accepted per month">
            {data.trend.map((t) => (
              <div key={t.month} className="bar-col" title={`${t.month}: ${t.quotations} created, ${t.accepted} accepted`}>
                <div className="bar" style={{ height: `${(t.quotations / peak) * 100}%` }}>
                  <div className="bar-accepted" style={{ height: t.quotations ? `${(t.accepted / t.quotations) * 100}%` : 0 }} />
                </div>
                <span className="bar-label">{t.month.slice(5)}</span>
              </div>
            ))}
          </div>
          <p className="legend small"><span className="dot created" /> created <span className="dot accepted" /> accepted</p>
        </section>
        <section className="card">
          <h2>By status</h2>
          <StatusList title="Quotations" values={data.quotations_by_status} />
          <StatusList title="Leads" values={data.leads_by_status} />
        </section>
      </div>

      {data.team && (
        <section className="card">
          <h2>Team</h2>
          <table>
            <thead>
              <tr><th>Name</th><th>Quotations</th><th>Accepted</th><th>Open leads</th><th>Follow-ups done</th>
                <th>Overdue</th></tr>
            </thead>
            <tbody>
              {data.team.map((m) => (
                <tr key={m.membership_id}>
                  <td>{m.name}<span className="muted small"> · {roleLabel(m.role as Role)}</span></td>
                  <td>{m.quotations_created}</td><td>{m.quotations_accepted}</td><td>{m.open_leads}</td>
                  <td>{m.follow_ups_completed}</td>
                  <td className={m.follow_ups_overdue ? "warn-text" : ""}>{m.follow_ups_overdue}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}
    </div>
  );
}

function StatusList({ title, values }: { title: string; values: Record<string, number> }) {
  const entries = Object.entries(values);
  return (
    <div className="status-list">
      <h3>{title}</h3>
      {entries.length === 0 ? <p className="muted small">None yet.</p> : (
        <ul>{entries.map(([k, v]) => <li key={k}><span>{titleCase(k)}</span><strong>{v}</strong></li>)}</ul>
      )}
    </div>
  );
}
