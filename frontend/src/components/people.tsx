import { useQuery } from "@tanstack/react-query";
import { api } from "../api/client";
import type { Member } from "../api/types";
import { isManager, useAuth } from "../auth/AuthContext";

/** The showroom's members, for names and assignee pickers. Only managers can list the team; for everyone else
 * the only name we know is their own. */
export function useMembers() {
  const { session } = useAuth();
  const tenant = session?.active_tenant;
  const manager = isManager(tenant?.role ?? null);
  const q = useQuery({
    queryKey: ["members"], enabled: manager,
    queryFn: () => api<Member[]>("/api/v1/showroom/tenants/current/members"),
  });
  const active = (q.data ?? []).filter((m) => m.status === "ACTIVE");
  const nameOf = (id: string | null | undefined) => {
    if (!id) return "Unassigned";
    if (id === tenant?.membership_id) return "You";
    const m = q.data?.find((x) => x.id === id);
    return m ? (m.full_name || m.email) : "Another team member";
  };
  return { members: active, nameOf, manager, me: tenant?.membership_id ?? null };
}

export function AssigneeSelect({ value, onChange, allowNone = false, label = "Assigned to" }: {
  value: string; onChange: (v: string) => void; allowNone?: boolean; label?: string;
}) {
  const { members, manager } = useMembers();
  if (!manager) return null;
  return (
    <label>{label}
      <select value={value} onChange={(e) => onChange(e.target.value)}>
        {allowNone && <option value="">Unassigned</option>}
        {!allowNone && <option value="">Default</option>}
        {members.map((m) => <option key={m.id} value={m.id}>{m.full_name || m.email}</option>)}
      </select>
    </label>
  );
}
