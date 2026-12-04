import { useMutation, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { api } from "../api/client";
import { useAuth } from "../auth/AuthContext";
import { titleCase } from "../components/format";
import { Empty, ErrorText, PageHeader, download } from "../components/ui";

interface ActivityReport {
  from: string; to: string; metrics: string[];
  rows: ({ membership_id: string; name: string; role: string | null; active: boolean } & Record<string, number | string | boolean | null>)[];
}

const isoDay = (d: Date) => d.toISOString().slice(0, 10);
const SHOWN = ["quotations_created", "quotations_issued", "quotations_accepted", "leads_created", "leads_booked",
  "leads_lost", "follow_ups_completed", "follow_ups_missed", "follow_ups_overdue", "test_rides_completed"];

export function Reports() {
  const { session } = useAuth();
  const owner = session?.active_tenant?.role === "OWNER";
  const [from, setFrom] = useState(isoDay(new Date(Date.now() - 29 * 86_400_000)));
  const [to, setTo] = useState(isoDay(new Date()));
  const report = useQuery({
    queryKey: ["report", from, to],
    queryFn: () => api<ActivityReport>(`/api/v1/reports/salesperson-activity?from=${from}&to=${to}`),
  });
  const exportFile = useMutation({
    mutationFn: async ({ path, format }: { path: string; format: "csv" | "xlsx" }) => download(
      await api<Response>(`/api/v1/reports/${path}?from=${from}&to=${to}&format=${format}`, { raw: true }), `${path}.${format}`),
  });
  return (
    <div className="stack">
      <PageHeader title="Reports" />
      <section className="card">
        <div className="toolbar">
          <label>From<input type="date" value={from} onChange={(e) => setFrom(e.target.value)} /></label>
          <label>To<input type="date" value={to} onChange={(e) => setTo(e.target.value)} /></label>
        </div>
        <ErrorText error={report.error ?? exportFile.error} />
      </section>
      <section className="card">
        <div className="page-head"><h2>Salesperson activity</h2>
          <div className="actions">
            <button onClick={() => exportFile.mutate({ path: "salesperson-activity/export", format: "csv" })}>CSV</button>
            <button onClick={() => exportFile.mutate({ path: "salesperson-activity/export", format: "xlsx" })}>Excel</button>
          </div>
        </div>
        {report.data?.rows.length ? (
          <table>
            <thead><tr><th>Name</th>{SHOWN.map((m) => <th key={m} className="num">{titleCase(m).replace("Follow Ups", "Follow-ups")}</th>)}</tr></thead>
            <tbody>{report.data.rows.map((r) => (
              <tr key={r.membership_id}><td>{r.name}{!r.active && <span className="muted small"> (former)</span>}</td>
                {SHOWN.map((m) => <td key={m} className="num">{String(r[m] ?? 0)}</td>)}</tr>
            ))}</tbody>
          </table>
        ) : <Empty>{report.isLoading ? "Loading…" : "No activity in this period."}</Empty>}
        <p className="muted small">Counts only. Days are calendar days in IST.</p>
      </section>
      <section className="card">
        <h2>Exports</h2>
        <p className="muted small">{owner ? "All records in the period." : "Your own records in the period."}</p>
        <div className="actions">
          <button onClick={() => exportFile.mutate({ path: "quotations/export", format: "xlsx" })}>Quotations (Excel)</button>
          <button onClick={() => exportFile.mutate({ path: "quotations/export", format: "csv" })}>Quotations (CSV)</button>
          <button onClick={() => exportFile.mutate({ path: "leads/export", format: "xlsx" })}>Leads (Excel)</button>
          <button onClick={() => exportFile.mutate({ path: "leads/export", format: "csv" })}>Leads (CSV)</button>
        </div>
      </section>
    </div>
  );
}
