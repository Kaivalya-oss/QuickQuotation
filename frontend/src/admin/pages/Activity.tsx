import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";
import type { Page } from "../../api/client";
import { titleCase, when } from "../../components/format";
import { Empty, ErrorText, PageHeader, Pager } from "../../components/ui";
import { A, api } from "../api";

export interface ActivityItem {
  id: string;
  actor_type: string;
  action: string;
  tenant_id: string | null;
  showroom: string | null;
  target_type: string | null;
  target_id: string | null;
  summary: string | null;
  at: string;
}

const ACTORS: Record<string, string> = { ADMIN: "Platform Admin", USER: "Showroom user", SYSTEM: "System" };

// Wording for actions where the code reads badly as plain words; everything else is shown in title case.
const ACTIONS: Record<string, string> = {
  ADMIN_CREATED: "Platform Admin created",
  ADMIN_MFA_ENROLLED: "Two-step verification set up",
  ADMIN_MFA_RESET: "Two-step verification reset",
  ADMIN_SIGNED_IN: "Platform Admin signed in",
  PROVISIONING_READY: "Database ready",
  PROVISIONING_FAILED: "Database setup failed",
  PROVISIONING_RETRIED: "Database setup retried",
  LEGAL_IDENTITY_SET: "Legal identity set",
  LEGAL_IDENTITY_CHANGE_REQUESTED: "Legal identity change requested",
  LEGAL_IDENTITY_APPROVED: "Legal identity change approved",
  LEGAL_IDENTITY_REJECTED: "Legal identity change rejected",
  PLAN_ENTITLEMENTS_SET: "Plan features changed",
  PLAN_REQUESTED: "Plan change requested",
  PLAN_REQUEST_APPROVED: "Plan request approved",
  PLAN_REQUEST_REJECTED: "Plan request declined",
  SUBSCRIPTION_PLAN_SET: "Plan assigned",
  SUBSCRIPTION_STATUS_SET: "Subscription status set",
  SUBSCRIPTION_CANCELLATION_SCHEDULED: "Subscription set to end",
  SUBSCRIPTION_RESUMED: "Subscription end undone",
};
export const actionLabel = (action: string) => ACTIONS[action] ?? titleCase(action);

export function ActivityTable({ items, compact = false }: { items: ActivityItem[]; compact?: boolean }) {
  if (!items.length) return <Empty>Nothing has happened yet.</Empty>;
  return (
    <table>
      <thead>
        <tr><th>When</th><th>What</th><th>Showroom</th>{!compact && <th>By</th>}{!compact && <th>Details</th>}</tr>
      </thead>
      <tbody>
        {items.map((a) => (
          <tr key={a.id}>
            <td className="small">{when(a.at)}</td>
            <td>{actionLabel(a.action)}</td>
            <td>{a.tenant_id ? <Link to={`/showrooms/${a.tenant_id}`}>{a.showroom ?? "Showroom"}</Link> : "—"}</td>
            {!compact && <td className="small">{ACTORS[a.actor_type] ?? titleCase(a.actor_type)}</td>}
            {!compact && <td className="small">{a.summary ?? (a.target_type === "plan" ? `Plan ${a.target_id}` : "")}</td>}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function Activity() {
  const [page, setPage] = useState(1);
  const q = useQuery({
    queryKey: ["activity", page, 25],
    queryFn: () => api<Page<ActivityItem>>(`${A}/activity?page=${page}&page_size=25`),
    placeholderData: (prev) => prev,
  });
  return (
    <div className="stack">
      <PageHeader title="Activity" />
      <section className="card">
        <p className="muted small">Everything done on the platform: by you, by showroom staff, and by the system.</p>
        <ErrorText error={q.error} />
        {q.data && <ActivityTable items={q.data.items} />}
        {q.data && <Pager page={page} pages={q.data.pages} onPage={setPage} />}
      </section>
    </div>
  );
}
