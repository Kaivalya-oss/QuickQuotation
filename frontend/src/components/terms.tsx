import { rupees } from "./format";

/** Months sold together, as the server prices them. */
export interface Term { months: number; discount_percent: number; amount: string; saving: string }

export function TermSelect({ terms, value, onChange }: { terms: Term[]; value: number; onChange: (months: number) => void }) {
  return (
    <label>How long
      <select value={value} onChange={(e) => onChange(Number(e.target.value))}>
        {terms.map((t) => <option key={t.months} value={t.months}>
          {t.months === 1 ? "1 month" : t.months === 12 ? "1 year" : `${t.months} months`} · {rupees(t.amount)}
          {t.discount_percent > 0 && ` (${t.discount_percent}% off, saves ${rupees(t.saving)})`}</option>)}
      </select></label>
  );
}
