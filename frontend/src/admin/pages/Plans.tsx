import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { rupees } from "../../components/format";
import { Empty, ErrorText, Modal, PageHeader } from "../../components/ui";
import { A, api, type Plan } from "../api";
import { fieldMessages, useEntitlements } from "./ShowroomDetail";
import { usePlans } from "./Showrooms";

export function Plans() {
  const plans = usePlans();
  const [editing, setEditing] = useState<Plan | "new" | null>(null);
  const [features, setFeatures] = useState<Plan | null>(null);

  return (
    <div className="stack">
      <PageHeader title="Plans">
        <button className="primary" onClick={() => setEditing("new")}>New plan</button>
      </PageHeader>
      <section className="card">
        <p className="muted small">
          Every plan includes the standard features. Price changes apply to the next payment each showroom makes;
          feature and limit changes apply to every showroom on the plan straight away.
        </p>
        <ErrorText error={plans.error} />
        {plans.data && (plans.data.length === 0 ? <Empty>No plans yet.</Empty> : (
          <table>
            <thead><tr><th>Plan</th><th>Code</th><th className="num">Price a month</th><th>Offered</th><th /></tr></thead>
            <tbody>
              {plans.data.map((p) => (
                <tr key={p.code}>
                  <td>{p.name}{p.description && <div className="muted small">{p.description}</div>}</td>
                  <td>{p.code}</td>
                  <td className="num">{rupees(p.price)}</td>
                  <td>{p.is_active ? "Yes" : <span className="muted">No</span>}</td>
                  <td className="actions">
                    <button onClick={() => setFeatures(p)}>Features and limits</button>
                    <button onClick={() => setEditing(p)}>Edit</button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        ))}
      </section>
      {editing && <PlanForm plan={editing === "new" ? null : editing} onClose={() => setEditing(null)} />}
      {features && <EntitlementsForm plan={features} onClose={() => setFeatures(null)} />}
    </div>
  );
}

function PlanForm({ plan, onClose }: { plan: Plan | null; onClose: () => void }) {
  const qc = useQueryClient();
  const [code, setCode] = useState(plan?.code ?? "");
  const [name, setName] = useState(plan?.name ?? "");
  const [price, setPrice] = useState(plan?.price ?? "");
  const [description, setDescription] = useState(plan?.description ?? "");
  const [active, setActive] = useState(plan?.is_active ?? true);

  const save = useMutation({
    mutationFn: () => plan
      ? api(`${A}/plans/${plan.code}`, { method: "PATCH", body: {
        name: name.trim(), price: Number(price).toFixed(2), description: description.trim() || null, is_active: active } })
      : api(`${A}/plans`, { body: {
        code: code.trim().toUpperCase(), name: name.trim(), price: Number(price).toFixed(2),
        description: description.trim() || null } }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["plans"] }); onClose(); },
  });
  const errors = fieldMessages(save.error);

  return (
    <Modal title={plan ? `Edit ${plan.name}` : "New plan"} open onClose={onClose} busy={save.isPending}
      onSubmit={() => save.mutate()}>
      <div className="stack">
        {!plan && (
          <label>
            Code
            <input value={code} onChange={(e) => setCode(e.target.value.toUpperCase())} required
              pattern="[A-Z][A-Z0-9_]{1,39}" placeholder="e.g. PREMIUM" />
            <span className="muted small">Capital letters, numbers and underscores. It can't be changed later.</span>
            {errors.code && <span className="error small">{errors.code}</span>}
          </label>
        )}
        <label>
          Name
          <input value={name} onChange={(e) => setName(e.target.value)} required minLength={2} maxLength={100} />
        </label>
        <label>
          Price a month (₹)
          <input inputMode="decimal" value={price} onChange={(e) => setPrice(e.target.value)} required
            pattern="\d+(\.\d{1,2})?" />
        </label>
        <label>
          Description (optional)
          <textarea value={description} onChange={(e) => setDescription(e.target.value)} maxLength={1000} />
        </label>
        {plan && (
          <label className="check">
            <input type="checkbox" checked={active} onChange={(e) => setActive(e.target.checked)} />
            Offered to showrooms (showrooms already on it keep it either way)
          </label>
        )}
        <ErrorText error={save.error} />
      </div>
    </Modal>
  );
}

function EntitlementsForm({ plan, onClose }: { plan: Plan; onClose: () => void }) {
  const qc = useQueryClient();
  const q = useEntitlements(plan.code);
  const [draft, setDraft] = useState<Record<string, boolean | number> | null>(null);
  const catalogue = q.data?.catalogue ?? [];
  // Unsaved edits sit on top of what the plan grants now; anything not granted uses the catalogue default.
  const value = (key: string, fallback: boolean | number) => draft?.[key] ?? q.data?.features[key] ?? fallback;

  const save = useMutation({
    mutationFn: () => {
      const features: Record<string, boolean | number> = {};
      for (const c of catalogue) if (c.kind !== "CORE") features[c.key] = value(c.key, c.default);
      return api(`${A}/plans/${plan.code}/entitlements`, { method: "PUT", body: { features } });
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["entitlements"] });
      qc.invalidateQueries({ queryKey: ["showroom"] });
      onClose();
    },
  });
  const set = (key: string, v: boolean | number) => setDraft({ ...(draft ?? {}), [key]: v });
  const errors = fieldMessages(save.error);

  return (
    <Modal title={`${plan.name}: features and limits`} open onClose={onClose} busy={save.isPending}
      onSubmit={() => save.mutate()} wide>
      <ErrorText error={q.error} />
      {q.data && (
        <div className="stack">
          <section>
            <h3>Limits</h3>
            <div className="grid-2">
              {catalogue.filter((c) => c.kind === "LIMIT").map((c) => (
                <label key={c.key}>
                  {c.label}
                  <input type="number" min={0} value={Number(value(c.key, c.default))}
                    onChange={(e) => set(c.key, Math.max(0, Math.floor(Number(e.target.value) || 0)))} />
                  {errors[c.key] && <span className="error small">{errors[c.key]}</span>}
                </label>
              ))}
            </div>
          </section>
          <section>
            <h3>Extra features</h3>
            <div className="choice-list">
              {catalogue.filter((c) => c.kind === "RESTRICTED").map((c) => (
                <label key={c.key} className="check">
                  <input type="checkbox" checked={Boolean(value(c.key, false))} onChange={(e) => set(c.key, e.target.checked)} />
                  {c.label}{!c.available && <span className="muted small">(not built yet)</span>}
                </label>
              ))}
            </div>
          </section>
          <section>
            <h3>Included in every plan</h3>
            <ul className="plain muted small">
              {catalogue.filter((c) => c.kind === "CORE").map((c) => <li key={c.key}>✓ {c.label}</li>)}
            </ul>
          </section>
          <ErrorText error={save.error} fields={false} />
        </div>
      )}
    </Modal>
  );
}
