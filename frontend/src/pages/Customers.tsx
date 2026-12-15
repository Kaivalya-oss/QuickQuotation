import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { api, type Page } from "../api/client";
import type { Customer } from "../api/types";
import { useRole } from "../auth/AuthContext";
import { day } from "../components/format";
import { Empty, ErrorText, Modal, PageHeader, Pager } from "../components/ui";

type Draft = { name: string; phone: string; email: string; address: string; city: string; notes: string;
  whatsapp_consent: boolean; reminders: boolean };
const blank: Draft = { name: "", phone: "", email: "", address: "", city: "", notes: "", whatsapp_consent: false, reminders: true };

export function useCustomerSearch(search: string, page = 1) {
  return useQuery({
    queryKey: ["customers", search, page],
    queryFn: () => api<Page<Customer>>(`/api/v1/customers?page=${page}&page_size=20&search=${encodeURIComponent(search)}`),
  });
}

export function Customers() {
  const role = useRole();
  const qc = useQueryClient();
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(1);
  const [editing, setEditing] = useState<Customer | "new" | null>(null);
  const list = useCustomerSearch(search, page);
  const remove = useMutation({
    mutationFn: (id: string) => api(`/api/v1/customers/${id}`, { method: "DELETE" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["customers"] }),
  });

  return (
    <div className="stack">
      <PageHeader title="Customers">
        <button className="primary" onClick={() => setEditing("new")}>New customer</button>
      </PageHeader>
      <section className="card">
        <div className="toolbar">
          <input type="search" placeholder="Search name, phone or email" value={search}
            onChange={(e) => { setSearch(e.target.value); setPage(1); }} aria-label="Search customers" />
        </div>
        {list.isLoading ? <p className="muted">Loading…</p> : list.data?.items.length ? (
          <table>
            <thead><tr><th>Name</th><th>Phone</th><th>Email</th><th>City</th><th>WhatsApp</th><th>Added</th><th /></tr></thead>
            <tbody>
              {list.data.items.map((c) => (
                <tr key={c.id}>
                  <td>{c.name}</td><td>{c.phone}</td><td>{c.email ?? "—"}</td><td>{c.city ?? "—"}</td>
                  <td>{c.opted_out ? "Opted out" : c.whatsapp_consent ? "Agreed" : "—"}</td>
                  <td>{day(c.created_at)}</td>
                  <td className="actions">
                    <button className="link" onClick={() => setEditing(c)}>Edit</button>
                    {role === "OWNER" && (
                      <button className="link danger" onClick={() => {
                        if (confirm(`Delete ${c.name}? Their quotations stay in the history.`)) remove.mutate(c.id);
                      }}>Delete</button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : <Empty>{search ? "No customers match." : "No customers yet."}</Empty>}
        <ErrorText error={list.error ?? remove.error} />
        {list.data && <Pager page={page} pages={list.data.pages} onPage={setPage} />}
      </section>
      {editing && <CustomerForm customer={editing === "new" ? null : editing} onClose={() => setEditing(null)} />}
    </div>
  );
}

export function CustomerForm({ customer, onClose, onSaved }: {
  customer: Customer | null; onClose: () => void; onSaved?: (c: Customer) => void;
}) {
  const qc = useQueryClient();
  const [d, setD] = useState<Draft>(customer ? {
    name: customer.name, phone: customer.phone, email: customer.email ?? "", address: customer.address ?? "",
    city: customer.city ?? "", notes: customer.notes ?? "", whatsapp_consent: customer.whatsapp_consent,
    reminders: customer.reminders,
  } : blank);
  const save = useMutation({
    mutationFn: () => {
      const body = { ...d, email: d.email || null, address: d.address || null, city: d.city || null,
        notes: d.notes || null };
      return customer
        ? api<Customer>(`/api/v1/customers/${customer.id}`, { method: "PUT", body })
        : api<Customer>("/api/v1/customers", { body });
    },
    onSuccess: (c) => { qc.invalidateQueries({ queryKey: ["customers"] }); onSaved?.(c); onClose(); },
  });
  const set = (k: keyof Draft) => (e: { target: { value: string; checked?: boolean } }) =>
    setD({ ...d, [k]: k === "whatsapp_consent" || k === "reminders" ? !!e.target.checked : e.target.value });

  return (
    <Modal open title={customer ? "Edit customer" : "New customer"} onClose={onClose} busy={save.isPending}
      onSubmit={(e: FormEvent) => { e.preventDefault(); save.mutate(); }}>
      <label>Name<input value={d.name} onChange={set("name")} required maxLength={150} /></label>
      <div className="grid-2">
        <label>Mobile<input value={d.phone} onChange={set("phone")} required inputMode="tel" placeholder="98765 43210" /></label>
        <label>Email<input type="email" value={d.email} onChange={set("email")} /></label>
      </div>
      <div className="grid-2">
        <label>Address<input value={d.address} onChange={set("address")} /></label>
        <label>City<input value={d.city} onChange={set("city")} /></label>
      </div>
      <label>Notes<textarea rows={2} value={d.notes} onChange={set("notes")} /></label>
      <label className="check">
        <input type="checkbox" checked={d.whatsapp_consent} onChange={set("whatsapp_consent")} />
        The customer agreed to receive quotations on WhatsApp
      </label>
      <label className="check">
        <input type="checkbox" checked={d.reminders} onChange={set("reminders")} />
        Automatic reminder emails
        {customer?.reminders_off_by === "CUSTOMER" && <span className="warn-text small">(stopped by the customer)</span>}
      </label>
      <ErrorText error={save.error} />
    </Modal>
  );
}
