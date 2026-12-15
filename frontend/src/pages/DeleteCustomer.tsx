import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api } from "../api/client";
import type { Customer } from "../api/types";
import { ErrorText, Modal } from "../components/ui";

interface Preview {
  quotations: number; open_quotations: number; accepted_quotations: number;
  open_leads: number; open_follow_ups: number; open_test_rides: number;
}

const many = (n: number, one: string, more = `${one}s`) => `${n} ${n === 1 ? one : more}`;

/** The Owner's confirmation before a customer is deleted for good. */
export function DeleteCustomer({ customer, onClose }: { customer: Customer; onClose: () => void }) {
  const qc = useQueryClient();
  const [sure, setSure] = useState(false);
  const url = `/api/v1/customers/${customer.id}`;
  const q = useQuery({ queryKey: ["customer-deletion", customer.id], queryFn: () => api<Preview>(`${url}/deletion`), gcTime: 0 });
  const remove = useMutation({
    mutationFn: () => api(url, { method: "DELETE" }),
    // Quotations, leads and test rides all showed this customer's name.
    onSuccess: () => { qc.removeQueries({ queryKey: ["customer-deletion"] }); qc.invalidateQueries(); onClose(); },
  });
  const d = q.data;
  const closing = d ? [
    d.open_quotations && many(d.open_quotations, "open quotation"), d.open_leads && many(d.open_leads, "open lead"),
    d.open_follow_ups && many(d.open_follow_ups, "follow-up"), d.open_test_rides && many(d.open_test_rides, "test ride"),
  ].filter(Boolean) : [];
  return (
    <Modal open danger title={`Delete ${customer.name}?`} onClose={onClose} submitLabel="Delete for good"
      busy={remove.isPending} disabled={!d || !sure} onSubmit={() => remove.mutate()}>
      <p><strong>This can't be undone.</strong></p>
      <div>
        <h3>Deleted</h3>
        <p>Name, phone, email, address, notes{d && d.quotations > 0 && `, and the PDFs of ${many(d.quotations, "quotation")}`}.</p>
      </div>
      {closing.length > 0 && <div><h3>Cancelled or closed</h3><p>{closing.join(", ")}.</p></div>}
      {d && d.quotations > 0 && (
        <div>
          <h3>Kept, without the name</h3>
          <p>Quotation numbers, vehicles, prices and dates, so your sales figures don't change.
            {d.accepted_quotations > 0 && <span className="warn-text"> This customer accepted {many(d.accepted_quotations, "quotation")}.
              Save the PDF first if you need it for your records.</span>}</p>
        </div>
      )}
      <label className="check">
        <input type="checkbox" checked={sure} onChange={(e) => setSure(e.target.checked)} />
        I understand these details can't be brought back
      </label>
      <ErrorText error={q.error ?? remove.error} />
    </Modal>
  );
}
