import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api } from "../api/client";
import type { Member } from "../api/types";
import { useAuth, type Role } from "../auth/AuthContext";
import { day, roleLabel } from "../components/format";
import { ErrorText, Modal, PageHeader, Status } from "../components/ui";

export function Team() {
  const qc = useQueryClient();
  const { session } = useAuth();
  const myRole = session?.active_tenant?.role;
  const me = session?.active_tenant?.membership_id;
  const owner = myRole === "OWNER";
  const [inviting, setInviting] = useState(false);
  const [roleFor, setRoleFor] = useState<Member | null>(null);
  const members = useQuery({ queryKey: ["members"], queryFn: () => api<Member[]>("/api/v1/showroom/tenants/current/members") });
  const usage = useQuery({ queryKey: ["staff-usage"],
    queryFn: () => api<{ count: number; limit: number; over_limit: boolean }>("/api/v1/showroom/staff-usage") });
  const refresh = () => { qc.invalidateQueries({ queryKey: ["members"] }); qc.invalidateQueries({ queryKey: ["staff-usage"] }); };
  const act = useMutation({
    mutationFn: ({ id, action }: { id: string; action: "deactivate" | "reactivate" }) =>
      api(`/api/v1/showroom/tenants/current/members/${id}/${action}`, { method: "POST" }),
    onSuccess: refresh,
  });
  // Heads of Sales manage Salespersons only; Owners manage everyone (the server enforces this too).
  const manageable = (m: Member) => m.id !== me && (owner || m.role === "SALESPERSON");

  return (
    <div className="stack">
      <PageHeader title="Team"><button className="primary" onClick={() => setInviting(true)}>Invite</button></PageHeader>
      {usage.data && (
        <p className={usage.data.over_limit ? "warn-text" : "muted"}>
          Staff: {usage.data.count} of {usage.data.limit} on your plan (Owners don't count).
          {usage.data.over_limit && " You're over the limit: deactivate someone before adding staff."}
        </p>
      )}
      <section className="card">
        <table>
          <thead><tr><th>Name</th><th>Role</th><th>Status</th><th>Joined</th><th /></tr></thead>
          <tbody>{members.data?.map((m) => (
            <tr key={m.id}>
              <td>{m.full_name ?? m.email}<div className="muted small">{m.email}</div></td>
              <td>{roleLabel(m.role)}</td><td><Status value={m.status} /></td>
              <td>{m.status === "INVITED" ? `Invite expires ${day(m.invitation_expires_at)}` : day(m.joined_at)}</td>
              <td><div className="actions">{manageable(m) && <>
                {m.status === "ACTIVE" && <button className="link danger" onClick={() => {
                  if (confirm(`Deactivate ${m.full_name ?? m.email}? They're signed out and their open work returns to the unassigned pool.`))
                    act.mutate({ id: m.id, action: "deactivate" });
                }}>Deactivate</button>}
                {m.status === "DEACTIVATED" && m.user_id && <button className="link" onClick={() => act.mutate({ id: m.id, action: "reactivate" })}>Reactivate</button>}
                {owner && m.status !== "DEACTIVATED" && <button className="link" onClick={() => setRoleFor(m)}>Change role</button>}
              </>}</div></td>
            </tr>
          ))}</tbody>
        </table>
        <ErrorText error={members.error ?? act.error} />
      </section>
      {inviting && <InviteDialog canInviteAnyRole={owner} onClose={() => setInviting(false)} onDone={refresh} />}
      {roleFor && <RoleDialog member={roleFor} onClose={() => setRoleFor(null)} onDone={refresh} />}
    </div>
  );
}

function InviteDialog({ canInviteAnyRole, onClose, onDone }: { canInviteAnyRole: boolean; onClose: () => void; onDone: () => void }) {
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<Role>("SALESPERSON");
  const [done, setDone] = useState(false);
  const save = useMutation({
    mutationFn: () => api<{ email_sent: boolean }>("/api/v1/showroom/tenants/current/invitations", { body: { email, role } }),
    onSuccess: () => { setDone(true); onDone(); },
  });
  return (
    <Modal open title="Invite someone" onClose={onClose} busy={save.isPending} submitLabel="Send invitation"
      onSubmit={done ? undefined : () => save.mutate()}>
      {done && !save.data?.email_sent ? <p className="warn-text">{email} was added, but the email couldn't be sent. Invite them again in a few minutes.</p>
        : done ? <p className="success">Invitation emailed to {email}. The link works once and expires in 72 hours.</p> : <>
        <label>Email<input type="email" value={email} onChange={(e) => setEmail(e.target.value)} required /></label>
        <label>Role<select value={role} onChange={(e) => setRole(e.target.value as Role)}>
          <option value="SALESPERSON">Salesperson</option>
          {canInviteAnyRole && <><option value="HEAD_OF_SALES">Head of Sales</option><option value="OWNER">Owner</option></>}
        </select></label>
      </>}
      <ErrorText error={save.error} />
    </Modal>
  );
}

function RoleDialog({ member, onClose, onDone }: { member: Member; onClose: () => void; onDone: () => void }) {
  const [role, setRole] = useState<Role>(member.role);
  const save = useMutation({
    mutationFn: () => api(`/api/v1/showroom/tenants/current/members/${member.id}/role`, { method: "PUT", body: { role } }),
    onSuccess: () => { onDone(); onClose(); },
  });
  return (
    <Modal open title={`Role for ${member.full_name ?? member.email}`} onClose={onClose} busy={save.isPending} onSubmit={() => save.mutate()}>
      <label>Role<select value={role} onChange={(e) => setRole(e.target.value as Role)}>
        <option value="SALESPERSON">Salesperson</option><option value="HEAD_OF_SALES">Head of Sales</option>
        <option value="OWNER">Owner</option></select></label>
      <ErrorText error={save.error} />
    </Modal>
  );
}
