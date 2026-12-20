import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { titleCase } from "../../components/format";
import { ErrorText, PageHeader } from "../../components/ui";
import { A, api } from "../api";
import { usePendingLegalRequests } from "../Layout";
import { ActivityTable, type ActivityItem } from "./Activity";

interface Dashboard {
  showrooms: { total: number; by_status: Record<string, number>; provisioning_failed: number };
  subscriptions: { by_status: Record<string, number>; by_plan: Record<string, number> };
}

const SHOWROOM_STATES = ["ACTIVE", "AWAITING_OWNER", "PROVISIONING", "SUSPENDED", "CLOSED"];
const SUB_STATES = ["ACTIVE", "PENDING", "NO_PLAN", "PAST_DUE", "GRACE", "CANCELLED"];

export function Overview() {
  const dash = useQuery({ queryKey: ["dashboard"], queryFn: () => api<Dashboard>(`${A}/dashboard`) });
  const recent = useQuery({
    queryKey: ["activity", 1, 8],
    queryFn: () => api<{ items: ActivityItem[] }>(`${A}/activity?page=1&page_size=8`),
  });
  const pending = usePendingLegalRequests();
  const d = dash.data;

  return (
    <div className="stack">
      <PageHeader title="Overview">
        <Link className="button primary" to="/showrooms?new=1">New showroom</Link>
      </PageHeader>
      <ErrorText error={dash.error} />
      {d && (
        <>
          <section className="tiles">
            <Link className="tile" to="/showrooms">
              <span className="tile-value">{d.showrooms.total}</span>
              <span className="tile-label">Showrooms</span>
            </Link>
            {SHOWROOM_STATES.filter((s) => d.showrooms.by_status[s]).map((s) => (
              <Link key={s} className="tile" to={`/showrooms?status=${s}`}>
                <span className="tile-value">{d.showrooms.by_status[s]}</span>
                <span className="tile-label">{titleCase(s)}</span>
              </Link>
            ))}
            <div className={`tile${d.showrooms.provisioning_failed ? " warn" : ""}`}>
              <span className="tile-value">{d.showrooms.provisioning_failed}</span>
              <span className="tile-label">Database setup failed</span>
            </div>
            <Link className={`tile${pending.data?.length ? " warn" : ""}`} to="/legal-requests">
              <span className="tile-value">{pending.data?.length ?? "—"}</span>
              <span className="tile-label">Legal requests waiting</span>
            </Link>
          </section>
          <div className="two-col">
            <section className="card">
              <h2>Recent activity</h2>
              <ErrorText error={recent.error} />
              {recent.data && <ActivityTable items={recent.data.items} compact />}
              <p><Link to="/activity">All activity</Link></p>
            </section>
            <section className="card">
              <h2>Subscriptions</h2>
              <dl className="facts">
                {SUB_STATES.map((s) => (
                  <div key={s} className="contents">
                    <dt><Link to={`/subscriptions?status=${s}`}>{s === "NO_PLAN" ? "No plan yet" : titleCase(s)}</Link></dt>
                    <dd className="num">{d.subscriptions.by_status[s] ?? 0}</dd>
                  </div>
                ))}
              </dl>
              <h3>By plan</h3>
              <dl className="facts">
                {Object.entries(d.subscriptions.by_plan).map(([plan, n]) => (
                  <div key={plan} className="contents"><dt>{plan}</dt><dd className="num">{n}</dd></div>
                ))}
              </dl>
            </section>
          </div>
        </>
      )}
    </div>
  );
}
