// The Platform Admin's own API client: admin refresh endpoint and its own storage key, so an admin session and a
// showroom session in the same browser never touch each other.
import type { Term } from "../components/terms";
import { createClient } from "../api/client";

export const A = "/api/v1/admin";

export const { api, storeTokens, clearTokens, hasRefreshToken, resumeSession, setSignedOutHandler } = createClient({
  refreshPath: `${A}/auth/refresh`,
  storageKey: "qq.admin.refresh",
});

export interface Provisioning {
  state: string;
  /** CUSTOMER: the showroom keeps the database on its own server. */
  held_by: "PLATFORM" | "CUSTOMER";
  host: string | null;
  attempts: number;
  last_error_code: string | null;
  failed_at_state: string | null;
}

export interface ShowroomSummary {
  id: string;
  name: string;
  slug: string;
  status: string;
  created_at: string;
  activated_at: string | null;
  /** Only until the first payment. */
  trial_ends_at: string | null;
  suspended_reason: string | null;
  closed_at: string | null;
  closed_reason: string | null;
  delete_after: string | null;
  deleted_at: string | null;
  provisioning: Provisioning | null;
  subscription: { plan_code: string; status: string } | null;
}

export interface Plan {
  terms: Term[];
  code: string;
  name: string;
  price: string;
  currency: string;
  description: string | null;
  is_active: boolean;
}

export interface BillingView {
  status: string;
  current_period_start: string | null;
  due_date: string | null;
  cancel_at_period_end: boolean;
  grace_until: string | null;
  cancelled_at: string | null;
  read_only: boolean;
  days_until_due: number | null;
  days_overdue: number | null;
  read_only_from: string | null;
  trial_ends_at: string | null;
  trial_days_left: number | null;
}

export interface LegalIdentity {
  legal_name: string;
  trade_name: string | null;
  gstin: string | null;
  address_line1: string;
  address_line2: string | null;
  city: string;
  state: string;
  pincode: string;
  verified_at?: string | null;
}

export const LEGAL_FIELDS: { key: keyof LegalIdentity; label: string; required?: boolean }[] = [
  { key: "legal_name", label: "Legal name", required: true },
  { key: "trade_name", label: "Trade name" },
  { key: "gstin", label: "GSTIN" },
  { key: "address_line1", label: "Address line 1", required: true },
  { key: "address_line2", label: "Address line 2" },
  { key: "city", label: "City", required: true },
  { key: "state", label: "State", required: true },
  { key: "pincode", label: "PIN code", required: true },
];
