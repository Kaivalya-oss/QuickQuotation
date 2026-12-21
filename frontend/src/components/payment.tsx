import { useMutation } from "@tanstack/react-query";
import { useRef, useState } from "react";
import { api } from "../api/client";
import { rupees } from "./format";
import { ErrorText, Modal } from "./ui";

/** Paying online. The browser only opens the payment page; the server finds out for itself whether it was paid. */

export type OrderBody = { plan_code: string; months?: number; amount: string } | { credits: number; amount: string };
interface Order {
  id: string; amount: string; currency: string; status: "CREATED" | "DONE" | "EXPIRED" | "ATTENTION" | "RESOLVED";
  provider: "razorpay" | "test"; key_id: string | null; provider_order_id: string;
}
interface RazorpayOptions {
  key: string; order_id: string; amount: number; currency: string; name: string; description: string;
  timeout: number; handler: () => void; modal: { ondismiss: () => void };
}
declare global {
  interface Window { Razorpay?: new (options: RazorpayOptions) => { open: () => void } }
}

const ORDERS = "/api/v1/showroom/payments/orders";
const SCRIPT = "https://checkout.razorpay.com/v1/checkout.js";
const pause = (ms: number) => new Promise((r) => setTimeout(r, ms));

/** Rupee text times a whole number, in paise so nothing is lost to rounding. */
export const times = (price: string, n: number) => ((Math.round(Number(price) * 100) * n) / 100).toFixed(2);

function loadCheckout(): Promise<void> {
  if (window.Razorpay) return Promise.resolve();
  return new Promise((resolve, reject) => {
    const s = document.createElement("script");
    s.src = SCRIPT;
    s.onload = () => resolve();
    s.onerror = () => { s.remove(); reject(new Error("checkout")); };
    document.head.append(s);
  });
}

type Stage = "idle" | "paying" | "checking" | "done" | "attention" | "slow" | "unpaid" | "blocked";

export function usePayment(what: string, doneText: string, onDone: () => void) {
  const [stage, setStage] = useState<Stage>("idle");
  const [test, setTest] = useState<Order | null>(null);
  const settled = useRef(false);

  async function follow(id: string, seconds: number, otherwise: Stage) {
    setStage("checking");
    for (let waited = 0; waited <= seconds; waited += 2) {
      try {
        const o = await api<Order>(`${ORDERS}/${id}${waited === 0 ? "/check" : ""}`, waited === 0 ? { method: "POST" } : undefined);
        if (o.status === "DONE") { setStage("done"); onDone(); return; }
        if (o.status === "ATTENTION" || o.status === "RESOLVED") { setStage("attention"); return; }
      } catch { /* a dropped connection: keep asking */ }
      await pause(2000);
    }
    setStage(otherwise);
  }

  const start = useMutation({
    mutationFn: async (body: OrderBody) => {
      setStage("paying");
      const o = await api<Order>(ORDERS, { body });
      if (o.provider === "test") { setTest(o); return; }
      try { await loadCheckout(); } catch { setStage("blocked"); return; }
      settled.current = false;
      new window.Razorpay!({
        key: o.key_id!, order_id: o.provider_order_id, amount: Math.round(Number(o.amount) * 100), currency: o.currency,
        name: "QuickQuotation", description: what, timeout: 900,
        handler: () => { settled.current = true; void follow(o.id, 60, "slow"); },
        // Closed without paying, or paid in a bank app and then closed: look for a few seconds before saying which.
        modal: { ondismiss: () => { if (!settled.current) void follow(o.id, 6, "unpaid"); } },
      }).open();
    },
    onError: () => setStage("idle"),
  });
  const pretend = useMutation({
    mutationFn: (id: string) => api(`${ORDERS}/${id}/pretend`, { method: "POST" }),
    onSuccess: (_, id) => { setTest(null); void follow(id, 60, "slow"); },
  });

  const element = (
    <>
      <ErrorText error={start.error} />
      {stage === "checking" && <div className="card notice success" role="status">Checking your payment…</div>}
      {stage === "done" && <div className="card notice success" role="status"><strong>Paid. Thank you.</strong> {doneText}</div>}
      {stage === "attention" && <div className="card notice warn" role="status"><span>We received your payment, but something changed while you were
        paying, so it wasn't applied automatically. We've been told and will sort it out or refund you.</span></div>}
      {stage === "slow" && <div className="card notice warn" role="status"><span>Your bank is taking a while to confirm. You don't need to pay
        again: this updates by itself when it comes through, and you'll get an email.</span></div>}
      {stage === "unpaid" && <div className="card notice warn" role="status"><span>The payment wasn't completed. If money did leave your account,
        don't pay again: it will show here within a few minutes.</span></div>}
      {stage === "blocked" && <div className="card notice warn" role="status"><span>The payment page couldn't open. Check your internet connection
        or ad blocker and try again. Nothing was charged.</span></div>}
      {test && (
        <Modal open title="Test payment" submitLabel={`Pretend to pay ${rupees(test.amount)}`} busy={pretend.isPending}
          onClose={() => { setTest(null); setStage("unpaid"); }} onSubmit={() => pretend.mutate(test.id)}>
          <p>This is the test version: no money moves. Razorpay's payment page opens here once it is set up.</p>
          <ErrorText error={pretend.error} />
        </Modal>
      )}
    </>
  );
  return { start: (body: OrderBody) => { start.reset(); start.mutate(body); }, element, busy: stage === "paying" || stage === "checking" };
}
