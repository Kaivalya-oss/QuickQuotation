// Shapes returned by the QuickQuotation API (money is always a decimal string).

export interface Customer {
  id: string; name: string; phone: string; email: string | null; address: string | null; city: string | null;
  notes: string | null; whatsapp_consent: boolean; opted_out: boolean;
  reminders: boolean; reminders_off_by: "CUSTOMER" | "STAFF" | null; created_by: string; created_at: string;
}

export interface Brand { id: string; name: string }
export interface VehicleModel { id: string; brand_id: string; name: string; category: string | null }
export interface Variant {
  id: string; model_id: string; name: string; fuel_type: string | null; colour: string | null;
  ex_showroom_price: string; insurance_price: string; rto_price: string; other_charges: string; is_active: boolean;
  model_name: string | null; brand_name: string | null;
}
export interface Accessory { id: string; name: string; price: string; is_active: boolean; variant_ids: string[] }
export interface Offer {
  id: string; title: string; type: "AMOUNT" | "PERCENTAGE"; value: string; valid_from: string; valid_to: string;
  applies_to_all: boolean; is_active: boolean; variant_ids: string[];
}
export interface InventoryUnit {
  id: string; variant_id: string; chassis_number: string; engine_number: string | null; colour: string | null;
  status: "AVAILABLE" | "RESERVED" | "SOLD"; reserved_for_quotation_id: string | null; reserved_at: string | null;
  arrived_on: string | null; sold_at: string | null;
}

export interface DiscountValue { type: "AMOUNT" | "PERCENTAGE"; value: string; amount: string }
export interface QuotationOption {
  position: number; variant_id: string; vehicle: string; ex_showroom_price: string; insurance_price: string;
  rto_price: string; other_charges: string; accessories: { id: string; name: string; price: string }[];
  custom_items: { label: string; amount: string }[]; accessories_total: string; custom_items_total: string;
  on_road_price: string; offer: { id: string; title: string } | null; offer_discount: string;
  government_discount: DiscountValue; company_discount: DiscountValue; total_discount: string; final_price: string;
}
export type QuotationStatus = "DRAFT" | "ISSUED" | "SENT" | "ACCEPTED" | "REJECTED" | "EXPIRED" | "CANCELLED";
/** Returned when a quotation is created: the lead it was added to (found or started) and anything booked on it. */
export interface QuotationLead {
  id: string; created: boolean; status: string; follow_up_id: string | null; test_ride_id: string | null;
}
export interface Quotation {
  id: string; number: string; status: QuotationStatus; version: number; payment_mode: "CASH" | "FINANCE";
  valid_until: string | null; notes: string | null;
  /** deleted: their details and PDFs are gone; only the figures are left. */
  customer: { id: string; name: string; phone: string; email: string | null; deleted: boolean };
  created_by: string; created_at: string; updated_at: string; issued_at: string | null; accepted_at: string | null;
  primary: QuotationOption; comparison: QuotationOption | null;
}
export interface HistoryEvent {
  sequence: number; operation: string; actor: string | null; actor_role: string; reason: string | null;
  post_acceptance: boolean; changes: { field: string; old: unknown; new: unknown }[]; version: number; at: string;
}
export interface QuotationDocument { id: string; version: number; generated_at: string; source: string; size_bytes: number }
export interface Message {
  id: string; kind: "QUOTATION" | "QUOTATION_EXPIRING" | "TEST_RIDE"; channel: "EMAIL" | "WHATSAPP"; status: string; recipient: string; quotation_version: number;
  attempts: number; error_code: string | null; dispatched_at: string | null; created_at: string;
  history?: { status: string; detail: string | null; at: string }[];
}

export type LeadStatus = "NEW" | "CONTACTED" | "TEST_RIDE" | "BOOKED" | "LOST";
export type Urgency = "HOT" | "WARM" | "COLD";
export interface Lead {
  id: string; urgency: Urgency | null; status: LeadStatus; version: number; source: string | null; notes: string | null;
  lost_reason: string | null; customer: { id: string; name: string; phone: string }; assigned_to: string | null;
  created_by: string; interested_variant_id: string | null; quotation_ids: string[]; last_activity_at: string;
  closed_at: string | null; created_at: string;
}
export interface Activity {
  id: string; subject_type: string; subject_id: string; action: string; actor: string | null;
  details: Record<string, unknown> | null; at: string;
}
export interface FollowUp {
  id: string; lead_id: string; type: "CALL" | "VISIT" | "WHATSAPP" | "EMAIL"; status: string; version: number;
  scheduled_at: string; assigned_to: string | null; notes: string | null; outcome: string | null;
  next_action: string | null; completed_at: string | null; closed_reason: string | null; overdue: boolean;
  rescheduled_from: string | null; rescheduled_to: string | null;
  /** Who it is with; null only if the customer row is gone. */
  customer: { id: string; name: string; phone: string; deleted: boolean } | null;
}
export interface TestRide {
  id: string; customer_id: string; lead_id: string | null; variant_id: string; assigned_to: string | null;
  status: "REQUESTED" | "CONFIRMED" | "COMPLETED" | "CANCELLED"; version: number; scheduled_at: string;
  notes: string | null; outcome: string | null; completed_at: string | null; cancelled_reason: string | null;
  /** Who it is with; null only if the customer row is gone. */
  customer: { id: string; name: string; phone: string; deleted: boolean } | null;
}
export interface Member {
  id: string; user_id: string | null; email: string; full_name: string | null; role: "OWNER" | "HEAD_OF_SALES" |
    "SALESPERSON"; status: "INVITED" | "ACTIVE" | "DEACTIVATED"; invitation_expires_at: string | null;
  joined_at: string | null;
}
export interface Notification {
  id: string; type: string; title: string; body: string | null; link: string | null; read_at: string | null;
  created_at: string;
}
