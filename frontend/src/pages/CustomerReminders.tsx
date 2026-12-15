import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api/client";
import { ErrorText } from "../components/ui";
import { Upsell } from "./Insights";

interface ReminderSettings { quotations: boolean; quotation_days: number; test_rides: boolean }
interface Example { subject: string; text: string }
interface View {
  included: boolean;
  unlocked_by?: string | null;
  settings: ReminderSettings;
  expiring_this_week: number;
  sent?: { quotations: number; test_rides: number; accepted_after: number };
  examples?: { quotations: Example; test_rides: Example };
  has_contact?: boolean;
}

const URL = "/api/v1/showroom/customer-reminders";

/** Settings tab: automatic emails to customers. */
export function CustomerReminders() {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["customer-reminders"], queryFn: () => api<View>(URL) });
  const [s, setS] = useState<ReminderSettings | null>(null);
  useEffect(() => { if (q.data) setS(q.data.settings); }, [q.data]);
  const save = useMutation({
    mutationFn: () => api<View>(URL, { method: "PUT", body: s }),
    onSuccess: (view) => qc.setQueryData(["customer-reminders"], view),
  });
  const d = q.data;
  if (!d || !s) return <ErrorText error={q.error} />;
  const n = d.expiring_this_week;
  const soon = n > 0 && <><strong>{n === 1 ? "1 quotation expires" : `${n} quotations expire`} in the next 7 days.</strong>{" "}</>;

  if (!d.included) {
    return (
      <section className="card stack">
        <h2>Reminders to customers</h2>
        <Upsell plan={d.unlocked_by}>
          <p>{soon}{n > 0 && (n === 1 ? "Nobody will remind that customer automatically." : "Nobody will remind those customers automatically.")}</p>
          <p className="muted">QuickQuotation can email customers before their quotation expires, and the day before a test ride.</p>
        </Upsell>
      </section>
    );
  }

  const changed = JSON.stringify(s) !== JSON.stringify(d.settings);
  const sent = d.sent!;
  return (
    <form className="stack" onSubmit={(e) => { e.preventDefault(); save.mutate(); }}>
      <section className="card stack">
        <h2>Reminders to customers</h2>
        <p className="muted">Sent by email between 9 AM and 9 PM, in your showroom's name. {soon}</p>
        <label className="check">
          <input type="checkbox" checked={s.quotations} onChange={(e) => setS({ ...s, quotations: e.target.checked })} />
          Before a quotation expires
        </label>
        {s.quotations && (
          <label>How long before
            <select value={s.quotation_days} onChange={(e) => setS({ ...s, quotation_days: Number(e.target.value) })}>
              {[1, 2, 3, 4, 5, 6, 7].map((x) => <option key={x} value={x}>{x} day{x === 1 ? "" : "s"}</option>)}
            </select>
          </label>
        )}
        <label className="check">
          <input type="checkbox" checked={s.test_rides} onChange={(e) => setS({ ...s, test_rides: e.target.checked })} />
          The day before a test ride
        </label>
        {!d.has_contact && (s.quotations || s.test_rides) && (
          <p className="warn-text">Customers won't know how to reach you. Add a phone number or email under{" "}
            <Link to="/settings?tab=branding">Quotation PDF</Link>.</p>
        )}
        <ErrorText error={save.error} />
        <div className="actions">
          <button className="primary" type="submit" disabled={!changed || save.isPending}>Save</button>
          {save.isSuccess && !changed && <span className="success">Saved.</span>}
        </div>
      </section>
      {(sent.quotations > 0 || sent.test_rides > 0) && (
        <section className="card">
          <h2>So far</h2>
          <p>{sent.quotations} quotation and {sent.test_rides} test ride reminder{sent.test_rides === 1 ? "" : "s"} sent.
            {sent.accepted_after > 0 && <> <strong>{sent.accepted_after} quotation{sent.accepted_after === 1 ? " was" : "s were"} accepted after the reminder.</strong></>}</p>
        </section>
      )}
      <section className="card stack">
        <h2>What customers receive</h2>
        {[d.examples!.quotations, d.examples!.test_rides].map((e) => (
          <div key={e.subject} className="mail-example"><strong>{e.subject}</strong><p>{e.text}</p></div>
        ))}
        <p className="muted small">Each customer gets one reminder per quotation or test ride, and can stop them with the link.
          Customers without an email address, with a newer quotation, or whose lead is booked or lost aren't reminded. Reminders
          count towards your monthly emails, but the last 20% is always kept for your quotations.</p>
      </section>
    </form>
  );
}
