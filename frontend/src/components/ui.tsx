import { useEffect, useRef, type FormEvent, type ReactNode } from "react";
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

export function ErrorText({ error }: { error: unknown }) {
  if (!error) return null;
  const message = error instanceof ApiError ? error.message : "Something went wrong. Please try again.";
  return <p className="error" role="alert">{message}</p>;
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

export const newKey = () => (crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random()}`);

/** Local date-time input value (IST shown by the browser's own zone) <-> ISO with offset. */
export const toInputDateTime = (iso: string) => {
  const d = new Date(iso);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
};
export const fromInputDateTime = (value: string) => new Date(value).toISOString();
