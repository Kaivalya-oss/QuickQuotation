import { useEffect, useRef, type FormEvent, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { ApiError } from "../api/client";
import { titleCase } from "./format";

export function PageHeader({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <header className="page-head">
      <h1>{title}</h1>
      <div className="actions">{children}</div>
    </header>
  );
}

export function Pager({ page, pages, onPage }: { page: number; pages: number; onPage: (p: number) => void }) {
  if (pages <= 1) return null;
  return (
    <nav className="pager" aria-label="Pages">
      <button disabled={page <= 1} onClick={() => onPage(page - 1)}>Previous</button>
      <span className="muted">Page {page} of {pages}</span>
      <button disabled={page >= pages} onClick={() => onPage(page + 1)}>Next</button>
    </nav>
  );
}

const TONES: Record<string, string> = {
  DRAFT: "grey", ISSUED: "blue", SENT: "blue", ACCEPTED: "green", REJECTED: "red", EXPIRED: "grey", CANCELLED: "grey",
  NEW: "blue", CONTACTED: "blue", TEST_RIDE: "amber", BOOKED: "green", LOST: "grey",
  SCHEDULED: "blue", COMPLETED: "green", MISSED: "red", RESCHEDULED: "grey",
  REQUESTED: "blue", CONFIRMED: "amber", ACTIVE: "green", INVITED: "amber", DEACTIVATED: "grey",
  PENDING: "amber", PROCESSING: "amber", RETRYABLE: "amber", UNKNOWN_OUTCOME: "red", DEAD_LETTER: "red",
  PAST_DUE: "amber", GRACE: "amber", FREE_TRIAL: "blue", TRIAL_ENDED: "red",
  PROVISIONING: "amber", AWAITING_OWNER: "amber", SUSPENDED: "red", CLOSED: "grey", FAILED: "red", DELETING: "red", DELETED: "grey", READY: "green",
  APPROVED: "green", WITHDRAWN: "grey",
};

export function Status({ value }: { value: string }) {
  return <span className={`status ${TONES[value] ?? "grey"}`}>{titleCase(value)}</span>;
}

/** A subscription's status. Before the first payment it's the free trial, if the showroom has opened. */
export function SubscriptionStatus({ status, trialEndsAt }: { status: string | null; trialEndsAt: string | null }) {
  if (trialEndsAt) return <Status value={new Date(trialEndsAt) > new Date() ? "FREE_TRIAL" : "TRIAL_ENDED"} />;
  return status ? <Status value={status} /> : <span className="muted">None</span>;
}

export function Empty({ children }: { children: ReactNode }) {
  return <p className="empty muted">{children}</p>;
}

/** Readable names for fields whose name alone reads badly. Anything else is turned from snake_case into words. */
const FIELD_NAMES: Record<string, string> = {
  ex_showroom_price: "Ex-showroom price", rto_price: "RTO price", other_charges: "Other charges",
  insurance_price: "Insurance price", valid_from: "Valid from", valid_to: "Valid to", valid_until: "Valid until",
  scheduled_at: "Date and time", from: "From date", to: "To date", date: "Date", page_size: "Rows per page",
  gstin: "GSTIN", pan: "PAN", owner_email: "Owner's email", plan_code: "Plan", credit_price: "Price", credits: "Credits", variant_id: "Vehicle",
  variant_ids: "Vehicles", customer_id: "Customer", lead_id: "Lead", assigned_to: "Assigned to",
};

function fieldName(loc: unknown[]): string | null {
  const key = [...loc].reverse().find((p) => typeof p === "string" && p !== "body" && p !== "query" && p !== "path");
  if (typeof key !== "string") return null;
  const words = key.replace(/_id$/, "").replace(/_/g, " ");
  return FIELD_NAMES[key] ?? words.charAt(0).toUpperCase() + words.slice(1);
}

/** The server's validation wording, in plain words. */
export function plainReason(msg: string): string {
  const m = msg.replace(/^Value error, /, "");
  const rules: [RegExp, (...g: string[]) => string][] = [
    [/^Input should be greater than or equal to (.+)$/, (n) => `must be ${n} or more`],
    [/^Input should be greater than (.+)$/, (n) => `must be more than ${n}`],
    [/^Input should be less than or equal to (.+)$/, (n) => `must be ${n} or less`],
    [/^Input should be less than (.+)$/, (n) => `must be less than ${n}`],
    [/^String should have at least 1 character$/, () => "can't be empty"],
    [/^String should have at least (\d+) characters?$/, (n) => `needs at least ${n} characters`],
    [/^String should have at most (\d+) characters?$/, (n) => `must be ${n} characters or fewer`],
    [/^List should have at least 1 item.*$/, () => "choose at least one"],
    [/^Field required$/, () => "is required"],
    [/^String should match pattern.*$/, () => "isn't in the right format"],
    [/^value is not a valid email address.*$/, () => "isn't a valid email address"],
    [/^Input should be a valid (date|datetime).*$/, () => "isn't a valid date"],
    [/^Input should be a valid (number|integer|decimal).*$/, () => "must be a number"],
    [/^Decimal input should have no more than (\d+) decimal places?$/, (n) => `can have at most ${n} decimal places`],
    [/^Input should be a valid .*$/, () => "isn't valid"],
  ];
  for (const [re, say] of rules) {
    const g = m.match(re);
    if (g) return say(...g.slice(1));
  }
  return m;
}

/** Each failed field from a validation error, as "Field: reason". */
export function fieldProblems(error: unknown): string[] {
  if (!(error instanceof ApiError) || !Array.isArray(error.details)) return [];
  const out: string[] = [];
  for (const d of error.details as { loc?: unknown[]; msg?: string }[]) {
    if (!d?.msg) continue;
    const name = fieldName(d.loc ?? []);
    const line = name ? `${name}: ${plainReason(d.msg)}` : plainReason(d.msg);
    if (!out.includes(line)) out.push(line);
  }
  return out;
}

/** An error message. For a validation error it also lists what was wrong with which field, unless `fields` is false
 * (for forms that already show that next to each field). */
export function ErrorText({ error, fields = true }: { error: unknown; fields?: boolean }) {
  if (!error) return null;
  const message = error instanceof ApiError ? error.message : "Something went wrong. Please try again.";
  const problems = fields ? fieldProblems(error) : [];
  return (
    <div className="error" role="alert">
      {message}
      {problems.length > 0 && (
        <ul style={{ margin: "0.2em 0 0", paddingLeft: "1.2em" }}>{problems.map((p) => <li key={p}>{p}</li>)}</ul>
      )}
    </div>
  );
}

/** For a page opened from a link (often a notification) to something the person can no longer see. */
export function Unavailable({ error, what, back, backLabel }: { error: unknown; what: string; back: string; backLabel: string }) {
  if (!(error instanceof ApiError && error.status === 404)) return <ErrorText error={error} />;
  return (
    <div className="card notice">
      <h2>This {what} isn't available</h2>
      <p className="muted">It may have been handed to someone else, or its customer deleted.</p>
      <Link to={back}>{backLabel}</Link>
    </div>
  );
}

/** A modal dialog using the native <dialog> element (focus trapping and Escape come with it). */
export function Modal({ title, open, onClose, children, onSubmit, submitLabel = "Save", busy = false, wide = false,
  danger = false, disabled = false }: {
  title: string; open: boolean; onClose: () => void; children: ReactNode; onSubmit?: (e: FormEvent) => void;
  submitLabel?: string; busy?: boolean; wide?: boolean; danger?: boolean; disabled?: boolean;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    if (open && !d.open) d.showModal();
    if (!open && d.open) d.close();
  }, [open]);
  return (
    <dialog ref={ref} className={`modal${wide ? " wide" : ""}`} onClose={onClose}>
      <form method="dialog" onSubmit={(e) => { if (onSubmit) { e.preventDefault(); onSubmit(e); } }}>
        <header><h2>{title}</h2><button type="button" className="link" onClick={onClose} aria-label="Close">✕</button></header>
        <div className="modal-body">{children}</div>
        {onSubmit && (
          <footer>
            <button type="button" onClick={onClose}>Cancel</button>
            <button className={danger ? "danger" : "primary"} type="submit" disabled={busy || disabled}>{busy ? "Working…" : submitLabel}</button>
          </footer>
        )}
      </form>
    </dialog>
  );
}

/** Saves a file the API returned (PDF, CSV, XLSX). */
export async function download(res: Response, fallbackName: string) {
  const blob = await res.blob();
  const disposition = res.headers.get("content-disposition") ?? "";
  const name = /filename="([^"]+)"/.exec(disposition)?.[1] ?? fallbackName;
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

/** Opens a PDF the API returned in a new tab. */
export async function openPdf(res: Response) {
  const url = URL.createObjectURL(await res.blob());
  window.open(url, "_blank", "noopener");
  setTimeout(() => URL.revokeObjectURL(url), 60_000);
}

let printFrame: HTMLIFrameElement | null = null;

/** Opens the print window for a PDF the API returned. Phones can't print from inside a page, so there it opens in a new tab. */
export async function printPdf(res: Response) {
  if (window.matchMedia("(pointer: coarse)").matches) return openPdf(res);
  const url = URL.createObjectURL(await res.blob());
  if (printFrame) { URL.revokeObjectURL(printFrame.src); printFrame.remove(); }
  const frame = printFrame = document.createElement("iframe"); // kept until the next print: removing it closes the print window
  frame.title = "Quotation to print";
  frame.style.cssText = "position:fixed;width:1px;height:1px;right:0;bottom:0;border:0;opacity:0;pointer-events:none";
  frame.onload = () => {
    try {
      frame.contentWindow!.focus();
      frame.contentWindow!.print();
    } catch { window.open(url, "_blank", "noopener"); } // the browser won't print from here: show the PDF instead
  };
  frame.src = url;
  document.body.append(frame);
}

export const newKey = () => (crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random()}`);

/** Local date-time input value (IST shown by the browser's own zone) <-> ISO with offset. */
export const toInputDateTime = (iso: string) => {
  const d = new Date(iso);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
};
export const fromInputDateTime = (value: string) => new Date(value).toISOString();
