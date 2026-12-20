import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import type { Page } from "../../api/client";
import { day, titleCase } from "../../components/format";
import { Empty, ErrorText, PageHeader, Pager, SubscriptionStatus } from "../../components/ui";
import { A, api } from "../api";

interface Row {
  tenant_id: string;
  showroom: string;
  plan_code: string | null;
  status: string | null;
  current_period_end: string | null;
  grace_until: string | null;
  trial_ends_at: string | null;
}

const STATUSES = ["ACTIVE", "PENDING", "NO_PLAN", "PAST_DUE", "GRACE", "CANCELLED"];

export function Subscriptions() {
  const [params, setParams] = useSearchParams();
  const status = params.get("status") ?? "";
  const [page, setPage] = useState(1);
  const q = useQuery({
    queryKey: ["subscriptions", status, page],
    queryFn: () => api<Page<Row>>(`${A}/subscriptions?page=${page}&page_size=25${status ? `&status=${status}` : ""}`),
    placeholderData: (prev) => prev,
  });

  return (
    <div className="stack">
      <PageHeader title="Subscriptions" />
      <section className="card">
        <div className="toolbar">
          <select aria-label="Status" value={status}
            onChange={(e) => { setPage(1); setParams(e.target.value ? { status: e.target.value } : {}); }}>
            <option value="">All statuses</option>
            {STATUSES.map((s) => <option key={s} value={s}>{s === "NO_PLAN" ? "No plan yet" : titleCase(s)}</option>)}
          </select>
        </div>
        <p className="muted small">
          A new showroom gets a 14-day free trial of the Advanced plan's features with Basic's limits (Pending here, or No plan yet if none was chosen), then is read-only until its first
          payment. When a paid period ends unpaid the subscription is Past due, moves to Grace 3 days later, and is Cancelled
          (showroom read-only) 7 days after that. Recording a payment on the showroom's page makes it active again at
          once.
        </p>
        <ErrorText error={q.error} />
        {q.data && (q.data.items.length === 0 ? <Empty>No subscriptions{status ? " with this status" : ""}.</Empty> : (
          <table>
            <thead><tr><th>Showroom</th><th>Plan</th><th>Status</th><th>Until</th><th>Grace until</th></tr></thead>
            <tbody>
              {q.data.items.map((r) => (
                <tr key={r.tenant_id}>
                  <td><Link to={`/showrooms/${r.tenant_id}`}>{r.showroom}</Link></td>
                  <td>{r.plan_code ?? <span className="muted">No plan yet</span>}</td>
                  <td><SubscriptionStatus status={r.status} trialEndsAt={r.trial_ends_at} /></td>
                  <td className="small">{r.trial_ends_at ? `Trial: ${day(r.trial_ends_at)}` : day(r.current_period_end)}</td>
                  <td className="small">{r.grace_until ? day(r.grace_until) : "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ))}
        {q.data && <Pager page={page} pages={q.data.pages} onPage={setPage} />}
      </section>
    </div>
  );
}
