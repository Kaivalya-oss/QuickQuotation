import type { Role } from "../auth/AuthContext";

const ROLE_LABELS: Record<Role, string> = { OWNER: "Owner", HEAD_OF_SALES: "Head of Sales", SALESPERSON: "Salesperson" };

export const roleLabel = (role: Role) => ROLE_LABELS[role] ?? role;

const inr = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 2 });

/** Money arrives from the API as decimal strings; format for display only (never for arithmetic). */
export const rupees = (value: string | number | null | undefined) =>
  value === null || value === undefined || value === "" ? "—" : inr.format(Number(value));

const dateTime = new Intl.DateTimeFormat("en-IN", { dateStyle: "medium", timeStyle: "short", timeZone: "Asia/Kolkata" });
const dateOnly = new Intl.DateTimeFormat("en-IN", { dateStyle: "medium", timeZone: "Asia/Kolkata" });

export const when = (iso: string | null | undefined) => (iso ? dateTime.format(new Date(iso)) : "—");
export const day = (iso: string | null | undefined) => (iso ? dateOnly.format(new Date(iso)) : "—");

export const titleCase = (value: string) =>
  value.toLowerCase().split("_").map((w) => w.charAt(0).toUpperCase() + w.slice(1)).join(" ");
