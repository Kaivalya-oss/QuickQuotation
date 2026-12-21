import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import type { Page } from "../../api/client";
import { day, titleCase } from "../../components/format";
import { Empty, ErrorText, Modal, PageHeader, Pager, Status, SubscriptionStatus } from "../../components/ui";
import { A, api, type Plan, type ShowroomSummary } from "../api";

const STATUSES = ["PROVISIONING", "AWAITING_OWNER", "ACTIVE", "SUSPENDED", "CLOSED"];

export function usePlans() {
  return useQuery({ queryKey: ["plans"], queryFn: () => api<Plan[]>(`${A}/plans`) });
}

/** What the admin most needs to know about where a showroom is, in a few words. */
export function setupNote(s: ShowroomSummary): string | null {
  if (s.deleted_at) return "Data deleted";
  if (s.status === "CLOSED" && s.delete_after) return `Data will be deleted on ${day(s.delete_after)}`;
  if (s.provisioning?.state === "AWAITING_DETAILS") return "Waiting for the customer's database details";
  if (s.provisioning?.state === "FAILED") {
    return s.provisioning.held_by === "CUSTOMER" ? "The customer's database can't be used" : "Database setup failed";
  }
  if (s.status === "PROVISIONING") return "Setting up the database";
  if (s.status === "AWAITING_OWNER") return "Waiting for the Owner to accept";
  return null;
}

export function Showrooms() {
  const [params, setParams] = useSearchParams();
  const status = params.get("status") ?? "";
  const [search, setSearch] = useState("");
  const [term, setTerm] = useState("");
  const [page, setPage] = useState(1);
  const [creating, setCreating] = useState(params.get("new") === "1");

  useEffect(() => {
    const t = setTimeout(() => { setTerm(search.trim()); setPage(1); }, 300);
    return () => clearTimeout(t);
  }, [search]);

  const q = useQuery({
    queryKey: ["showrooms", status, term, page],
    queryFn: () => {
      const qs = new URLSearchParams({ page: String(page), page_size: "20" });
      if (status) qs.set("status", status);
      if (term) qs.set("search", term);
      return api<Page<ShowroomSummary>>(`${A}/showrooms?${qs}`);
    },
    placeholderData: (prev) => prev,
    // Keep the list current while any showroom is still being set up.
    refetchInterval: (query) =>
      query.state.data?.items.some((s) => s.status === "PROVISIONING") ? 4000 : false,
  });

  return (
    <div className="stack">
      <PageHeader title="Showrooms">
        <button className="primary" onClick={() => setCreating(true)}>New showroom</button>
      </PageHeader>
      <section className="card">
        <div className="toolbar">
          <input type="search" aria-label="Search showrooms" placeholder="Search name or slug" value={search}
            onChange={(e) => setSearch(e.target.value)} />
          <select aria-label="Status" value={status}
            onChange={(e) => { setPage(1); setParams(e.target.value ? { status: e.target.value } : {}); }}>
            <option value="">All statuses</option>
            {STATUSES.map((s) => <option key={s} value={s}>{titleCase(s)}</option>)}
          </select>
        </div>
        <ErrorText error={q.error} />
        {q.data && (q.data.items.length === 0 ? (
          <Empty>{term || status ? "No showrooms match." : "No showrooms yet. Create the first one."}</Empty>
        ) : (
          <table>
            <thead><tr><th>Showroom</th><th>Status</th><th>Plan</th><th>Subscription</th><th>Created</th></tr></thead>
            <tbody>
              {q.data.items.map((s) => (
                <tr key={s.id}>
                  <td>
                    <Link to={`/showrooms/${s.id}`}>{s.name}</Link>
                    <span className="muted small"> · {s.slug}</span>
                    {setupNote(s) && <div className="small warn-text">{setupNote(s)}</div>}
                  </td>
                  <td><Status value={s.status} /></td>
                  <td>{s.subscription?.plan_code ?? "—"}</td>
                  <td><SubscriptionStatus status={s.subscription?.status ?? null} trialEndsAt={s.trial_ends_at} /></td>
                  <td className="small">{day(s.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ))}
        {q.data && <Pager page={page} pages={q.data.pages} onPage={setPage} />}
      </section>
      <NewShowroom open={creating} onClose={() => {
        setCreating(false);
        if (params.get("new")) { params.delete("new"); setParams(params); }
      }} />
    </div>
  );
}

function NewShowroom({ open, onClose }: { open: boolean; onClose: () => void }) {
  const plans = usePlans();
  const qc = useQueryClient();
  const navigate = useNavigate();
  const [name, setName] = useState("");
  const [slug, setSlug] = useState("");
  const [ownerEmail, setOwnerEmail] = useState("");
  const [planCode, setPlanCode] = useState("");
  const [heldBy, setHeldBy] = useState("PLATFORM");

  const create = useMutation({
    mutationFn: () => api<ShowroomSummary & { email_sent: boolean }>(`${A}/showrooms`, {
      body: { name: name.trim(), owner_email: ownerEmail.trim(), slug: slug.trim() || null, plan_code: planCode || null,
        database_held_by: heldBy },
    }),
    onSuccess: (s) => {
      qc.invalidateQueries({ queryKey: ["showrooms"] });
      qc.invalidateQueries({ queryKey: ["dashboard"] });
      setName(""); setSlug(""); setOwnerEmail(""); setPlanCode(""); setHeldBy("PLATFORM");
      onClose();
      navigate(`/showrooms/${s.id}`, { state: { created: ownerEmail.trim(), emailSent: s.email_sent } });
    },
  });

  return (
    <Modal title="New showroom" open={open} onClose={onClose} submitLabel="Create showroom" busy={create.isPending}
      onSubmit={() => create.mutate()}>
      <div className="stack">
        <label>
          Showroom name
          <input value={name} onChange={(e) => setName(e.target.value)} required minLength={2} maxLength={120} />
        </label>
        <label>
          Owner's email
          <input type="email" value={ownerEmail} onChange={(e) => setOwnerEmail(e.target.value)} required />
          <span className="muted small">They get an invitation to set a password and open the showroom.</span>
        </label>
        <label>
          Plan
          <select value={planCode} onChange={(e) => setPlanCode(e.target.value)}>
            <option value="">Choose later</option>
            {plans.data?.filter((p) => p.is_active).map((p) => (
              <option key={p.code} value={p.code}>{p.name} ({p.code})</option>
            ))}
          </select>
        </label>
        <label>
          Where its records are kept
          <select value={heldBy} onChange={(e) => setHeldBy(e.target.value)}>
            <option value="PLATFORM">On our server (usual)</option>
            <option value="CUSTOMER">On the customer's own server</option>
          </select>
          {heldBy === "CUSTOMER" && <span className="muted small">It opens once you connect their database: run
            {" "}<code>sudo qq connect-database</code> on our server. This choice can't be changed later.</span>}
        </label>
        <label>
          Web address name (optional)
          <input value={slug} onChange={(e) => setSlug(e.target.value.toLowerCase())}
            pattern="[a-z0-9][a-z0-9-]{1,78}[a-z0-9]" placeholder="Made from the name if left blank" />
          <span className="muted small">Lowercase letters, numbers and hyphens.</span>
        </label>
        <ErrorText error={create.error} />
      </div>
    </Modal>
  );
}
