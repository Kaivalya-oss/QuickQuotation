import type { Urgency } from "../api/types";

/** How soon the customer needs the vehicle. */
export const URGENCY: Record<Urgency, { label: string; meaning: string; tone: string }> = {
  HOT: { label: "Hot", meaning: "within a week", tone: "red" },
  WARM: { label: "Warm", meaning: "within a month", tone: "amber" },
  COLD: { label: "Cold", meaning: "later, or just looking", tone: "blue" },
};
export const URGENCIES = Object.keys(URGENCY) as Urgency[];

export function UrgencyBadge({ value }: { value: Urgency | null }) {
  if (!value) return <span className="muted">—</span>;
  const u = URGENCY[value];
  return <span className={`status ${u.tone}`} title={`Needs the vehicle ${u.meaning}`}>{u.label}</span>;
}

export function UrgencySelect({ value, onChange, none = "Not known" }:
  { value: Urgency | ""; onChange: (v: Urgency | "") => void; none?: string }) {
  return (
    <label>How soon do they need it?
      <select value={value} onChange={(e) => onChange(e.target.value as Urgency | "")}>
        <option value="">{none}</option>
        {URGENCIES.map((u) => <option key={u} value={u}>{URGENCY[u].label}: {URGENCY[u].meaning}</option>)}
      </select>
    </label>
  );
}
