# API Contract

This is the HTTP interface that the existing showroom and admin frontends call. It is written from the
**frontend's side**: the paths it requests, the shapes it sends and the shapes it reads. It was derived
from the frontend's request calls and TypeScript types, not from any backend implementation, so that
QuickQuotation's backend can be written independently and still serve the same clients.

> The frontend itself is listed in [OWNERSHIP_PROVENANCE.md](OWNERSHIP_PROVENANCE.md). Documenting the
> interface it expects does not approve reusing its code.

Field lists show what the frontend reads or sends. A backend may return more fields; it must not omit
these. `?` marks an optional field. Money is a decimal **string** in rupees (for example `"84500.00"`),
never a float. Times are ISO 8601 with offset. IDs are UUID strings.

**Accuracy.** Paths, methods, enumerations, the envelope and the request bodies listed for team, quotation,
lead and follow-up routes match what the frontend calls. Some response field lists (for example setup
status, database health, dashboard, PDF settings) are summarised, and a few routes (member reactivation,
DELETE on vehicles and leads) are proposed completions. Before building each route, check its shape
against the frontend's TypeScript types and record any difference here.

## 1. Conventions

### Base paths

| Prefix | Served to | Token |
|---|---|---|
| `/api/v1/showroom/...` | Showroom app: accounts, team, plan, settings | Showroom access token |
| `/api/v1/...` | Showroom app: business data (customers, quotations, …) | Showroom access token |
| `/api/v1/admin/...` | Platform Admin app only (separate host recommended) | Admin access token |

Configured in the frontend by `VITE_API_BASE_URL` and `VITE_ADMIN_API_BASE_URL`.

### Authentication

`Authorization: Bearer <access_token>`. The showroom is identified **only** by the server-side session
behind the token; any showroom ID in a path, query or body is never authority to access that showroom.

### Envelope

Every JSON response uses one envelope.

```json
{ "success": true, "data": { } }
```

```json
{
  "success": false,
  "error": { "code": "VALIDATION_ERROR", "message": "Human-readable text", "details": null }
}
```

- `message` is shown to the user and must be safe to display (no SQL, stack traces or secrets).
- `details` is `null`, an object, or (for `VALIDATION_ERROR`) a list of `{ "loc": ["body","email"], "msg": "...", "type": "..." }`.

Binary responses (PDF, Excel, CSV, logo image) are returned raw with the right `Content-Type` and
`Content-Disposition`; errors on those routes still use the JSON envelope.

### Pagination

List routes take `page` (1-based) and `page_size`, and return:

```json
{ "items": [ ], "total": 132, "page": 1, "page_size": 20, "pages": 7 }
```

### Error codes the frontend handles

| HTTP | `code` | Meaning / frontend behaviour |
|---|---|---|
| 400 | `BAD_REQUEST` | Generic invalid request |
| 401 | `UNAUTHORIZED`, `TOKEN_EXPIRED`, `SESSION_REVOKED` | Clears the session, returns to sign-in (admin app tries refresh first) |
| 403 | `FORBIDDEN` | Role not allowed |
| 403 | `PLAN_FEATURE_NOT_INCLUDED` | Feature not in the showroom's plan; UI shows "not in your plan" |
| 403 | `PLAN_STAFF_LIMIT` | `details: {limit, count}`; Owner told to deactivate someone or change plan |
| 403 | `SHOWROOM_SUSPENDED`, `SHOWROOM_READ_ONLY`, `SHOWROOM_NOT_READY` | Banner; writes disabled |
| 404 | `NOT_FOUND` | |
| 409 | `CONFLICT`, `DUPLICATE` | e.g. duplicate brand/model/variant, stale status change |
| 409 | `INVENTORY_UNAVAILABLE` | Unit already reserved |
| 422 | `VALIDATION_ERROR` | Field errors shown inline |
| 429 | `RATE_LIMITED` | Retry later |
| 5xx | `INTERNAL_ERROR` | Generic message only |

New codes may be added; the frontend falls back to `message`.

### Roles

`OWNER`, `HEAD_OF_SALES`, `SALESPERSON` (showroom). The Platform Admin is not a showroom role.

## 2. Showroom accounts — `/api/v1/showroom`

### Sign-in and sessions

| Method | Path | Request | Response `data` |
|---|---|---|---|
| POST | `/auth/login` | `{email, password}` | `PlatformTokens` |
| POST | `/auth/logout` | — | `null` |
| POST | `/auth/logout-all` | — | `{sessions_ended: number}` |
| POST | `/invitations/accept` | `{token, password, full_name?}` | `PlatformTokens` |

`PlatformTokens`:

```json
{
  "access_token": "...", "token_type": "bearer", "expires_in": 900,
  "user": { "id": "...", "email": "...", "full_name": "..." },
  "active_tenant": { "tenant_id": "...", "name": "...", "role": "OWNER", "membership_id": "...", "status": "ACTIVE" },
  "tenants": [ { "tenant_id": "...", "name": "...", "role": "SALESPERSON" } ]
}
```

`active_tenant` is `null` when the user has several showrooms and must choose.

### Context

| Method | Path | Request | Response `data` |
|---|---|---|---|
| GET | `/me` | — | `{user, active_tenant, tenants}` |
| POST | `/tenants/select` | `{tenant_id}` | `PlatformTokens` (new token bound to that showroom; refused unless the user has an active membership there) |
| GET | `/tenants/current/setup-status` | — | `{database_ready, owner_accepted, showroom_status, steps: [{key, done}]}` |
| GET | `/tenants/current/database/health` | — | `{status: "READY" \| "PROVISIONING" \| "FAILED", checked_at}` (no connection details) |

### Team

| Method | Path | Roles | Request | Response `data` |
|---|---|---|---|---|
| GET | `/tenants/current/members` | Owner, Head of Sales | — | `Member[]` |
| POST | `/tenants/current/invitations` | Owner (any role); Head of Sales (Salesperson only) | `{email, role}` | `Member & {invitation_token?}` — the token is returned only in development; production delivers it by email |
| POST | `/tenants/current/members/{id}/deactivate` | Owner; Head of Sales for Salespersons | — | `Member` |
| POST | `/tenants/current/members/{id}/reactivate` | Owner; Head of Sales for Salespersons | — | `Member` (subject to the staff limit) |
| PUT | `/tenants/current/members/{id}/role` | Owner | `{role}` | `Member` (subject to the staff limit) |
| GET | `/staff-usage` | Owner, Head of Sales | — | `{count, limit, over_limit}` |

`Member`: `{id, user_id?, email, full_name?, role, status: "INVITED" | "ACTIVE" | "DEACTIVATED", invited_at?, invitation_expires_at?, joined_at?}`.

Rules: the last active Owner cannot be deactivated or demoted; nobody changes their own role.

### Plan

| Method | Path | Response `data` |
|---|---|---|
| GET | `/entitlements` | `{plan_code?, standing, features: {[key]: boolean}, limits: {[key]: number}}` |
| GET | `/subscription` | `{plan_code, plan_name, price, status, current_period_end?, grace_until?}` (read-only; Owner) |

`standing`: `ACTIVE`, `GRACE`, `READ_ONLY`, `SUSPENDED`, `NONE`. Feature keys are listed in
[DATABASE_DESIGN.md §2.5](DATABASE_DESIGN.md#25-entitlement-catalogue).

### Quotation PDF settings (Owner)

| Method | Path | Request | Response |
|---|---|---|---|
| GET | `/pdf-settings` | — | `PdfSettings` |
| PUT | `/pdf-settings` | `PdfSettings` | `PdfSettings` (restricted options refused with `PLAN_FEATURE_NOT_INCLUDED`) |
| POST | `/pdf-settings/restore-default` | `{preset}` | `PdfSettings` |
| POST | `/pdf-settings/logo` | multipart `file` (PNG/JPEG, size-limited) | `{logo_id}` |
| GET | `/pdf-settings/logo/{id}` | — | image bytes |
| POST | `/pdf-settings/preview` | `{settings: PdfSettings, kind: "single" \| "comparison"}` | PDF bytes, header `X-Preview-Not-Applied` listing options the plan doesn't include |

`PdfSettings`: `{preset, accent_color, logo_id?, show_logo, header_text?, footer_text?, terms?, show_signature, layout options…}`.
Saved settings affect quotations generated **after** saving; existing quotations are not re-rendered.

### Legal identity (Owner)

The showroom's legal name, GSTIN and address printed on quotations; changes are verified by the Platform Admin.

| Method | Path | Request | Response `data` |
|---|---|---|---|
| GET | `/legal-identity` | — | `{legal_name, gstin?, address, verified_at?}` |
| GET | `/legal-identity/change-requests` | — | `ChangeRequest[]` |
| POST | `/legal-identity/change-requests` | `{proposed: {...}, reason}` | `ChangeRequest` |
| POST | `/legal-identity/change-requests/{id}/withdraw` | — | `ChangeRequest` |

`ChangeRequest`: `{id, proposed, reason, status: "PENDING" | "APPROVED" | "REJECTED" | "WITHDRAWN", decided_reason?, created_at, decided_at?}`.

## 3. Business data — `/api/v1`

Scoping rules apply to every list: a Salesperson sees records they own (created, assigned or quoted);
Owners and Heads of Sales see the showroom's records.

### Customers

| Method | Path | Roles | Notes |
|---|---|---|---|
| GET | `/customers?page=&page_size=&search=` | all | Paginated `Customer` |
| GET | `/customers/{id}` | all (scoped) | |
| POST | `/customers` | all | `{name, phone, email?, address?, city?, notes?, whatsapp_consent?}` |
| PUT | `/customers/{id}` | all (scoped) | same fields |
| DELETE | `/customers/{id}` | **Owner** | |

`Customer`: `{id, name, phone, email?, address?, city?, notes?, whatsapp_consent, created_by, created_at, updated_at}`.

### Vehicle catalogue

| Method | Path | Roles | Request |
|---|---|---|---|
| GET | `/catalog/brands` | all | — |
| POST | `/catalog/brands` | Owner, Head of Sales | `{name}` |
| GET | `/catalog/models?brand_id=` | all | — |
| POST | `/catalog/models` | Owner, Head of Sales | `{brand_id, name, category?}` |
| GET | `/catalog/accessories?variant_id=` | all | — |
| GET | `/vehicles?page=&page_size=&search=` | all | — |
| GET | `/vehicles/{id}` | all | — |
| POST | `/vehicles` | Owner, Head of Sales | `VariantBase` |
| PUT | `/vehicles/{id}` | Owner, Head of Sales | `VariantBase` |
| DELETE | `/vehicles/{id}` | Owner | soft-delete |

`VariantBase`: `{model_id, name, fuel_type?, colour?, ex_showroom_price, insurance_price, rto_price, other_charges?, is_active}`.
Duplicate brand, model or variant names (case-insensitive, per parent) return `409 DUPLICATE`.

### Inventory

| Method | Path | Request |
|---|---|---|
| GET | `/inventory?variant_id=&status=&page=` | — |
| GET | `/inventory/{id}` | — |
| POST | `/inventory` | `{variant_id, chassis_number, engine_number?, colour?}` (Owner, Head of Sales) |
| PUT | `/inventory/{id}` | same |
| POST | `/inventory/{id}/reserve` | `{quotation_id?, customer_id?}` → `409 INVENTORY_UNAVAILABLE` if taken |
| POST | `/inventory/{id}/release` | — |
| GET | `/inventory/summary/{variantId}` | → `{available, reserved, sold}` |

### Offers

`GET /offers?variant_id=&active=true` → `Offer[]`: `{id, title, type: "AMOUNT" | "PERCENTAGE", value, valid_from, valid_to, variant_ids?}`.

### Quotations

| Method | Path | Request / response |
|---|---|---|
| POST | `/quotations` | `QuotationCreate` → `Quotation` |
| GET | `/quotations?page=&status=&customer_id=&search=` | paginated `Quotation` |
| GET | `/quotations/{id}` | `Quotation` |
| GET | `/quotations/{id}/pdf` | PDF bytes |
| GET | `/quotations/compare/pdf?ids=a,b` | PDF bytes |
| PUT | `/quotations/{id}/discounts` | `{government_discount?, company_discount?, reason?}` → `Quotation` |
| PUT | `/quotations/{id}/status` | `{status, reason?}` → `Quotation` |
| GET | `/quotations/{id}/history` | `[{from_status, to_status, changed_by, reason?, at}]` |
| GET | `/quotations/{id}/discount-history` | `[{field, old, new, changed_by, reason?, at}]` |
| POST | `/quotations/{id}/send-whatsapp` | `{phone?, message?}` → `WhatsAppDispatchResponse` |
| POST | `/quotations/{id}/send-email` | `{email?, message?}` → `EmailDispatchResponse` |

`QuotationCreate`:

```json
{
  "customer_id": "...",
  "variant_id": "...",
  "compare_variant_id": null,
  "accessory_ids": [],
  "custom_items": [ { "label": "Extended warranty", "amount": "2500.00" } ],
  "offer_id": null,
  "compare_offer_id": null,
  "payment_mode": "CASH",
  "government_discount": { "type": "AMOUNT", "value": "0" },
  "company_discount": { "type": "PERCENTAGE", "value": "2" },
  "notes": null
}
```

`payment_mode`: `CASH` | `FINANCE`. Discount `type`: `AMOUNT` | `PERCENTAGE`. The server computes all
totals and enforces discount limits; client-sent totals are ignored.

`Quotation`: `{id, number, customer, created_by, status, payment_mode, primary: QuotationOption, comparison?: QuotationOption, notes?, valid_until?, created_at, updated_at}`.

`QuotationOption`: `{variant, ex_showroom_price, insurance_price, rto_price, accessories: [{id, name, price}], custom_items, accessories_total, offer?, offer_discount, government_discount, company_discount, total_discount, on_road_price, final_price}`.

Statuses: `DRAFT`, `GENERATED`, `SENT`, `ACCEPTED`, `REJECTED`, `EXPIRED`, `CANCELLED`. Allowed
transitions are enforced by the server.

`WhatsAppDispatchResponse`: `{status: "SENT" | "QUEUED" | "LINK", message_id?, whatsapp_url?, reason?}` —
`LINK` means a click-to-chat URL is returned because sending isn't available (no consent, opted out,
allowance used, or plan). `EmailDispatchResponse`: `{status: "SENT" | "QUEUED" | "FAILED", message_id?, reason?}`.

### Leads, follow-ups and test rides

| Method | Path | Request |
|---|---|---|
| GET | `/leads?page=&status=&assigned_to=&search=` | — |
| GET/PUT/DELETE | `/leads/{id}` | `{customer_id, assigned_to?, source?, interested_variant_id?, notes?}` |
| POST | `/leads` | same |
| PUT | `/leads/{id}/status` | `{to_status, reason?, from_status?}` — `from_status` lets the server refuse a stale change with `409` |
| GET | `/follow-ups?lead_id=&due=` | — |
| POST | `/follow-ups` | `{lead_id, scheduled_at, type: "CALL" \| "VISIT" \| "WHATSAPP" \| "EMAIL", notes?}` |
| POST | `/follow-ups/{id}/complete` | `{outcome?, notes?}` |
| POST | `/follow-ups/{id}/cancel` | `{reason?}` |
| GET | `/test-rides?date=&status=` | — |
| POST | `/test-rides` | `{lead_id?, customer_id, variant_id, scheduled_at, notes?}` |
| POST | `/test-rides/{id}/confirm` · `/complete` · `/cancel` | `{notes?}` |

Lead statuses: `NEW`, `CONTACTED`, `INTERESTED`, `TEST_RIDE`, `NEGOTIATION`, `BOOKED`, `PURCHASED`, `LOST`.

### Dashboard and reports

| Method | Path | Notes |
|---|---|---|
| GET | `/dashboard/overview?months=6` | `DashboardOverview`; contents depend on role |
| GET | `/reports/export?from=&to=&format=xlsx` | file bytes |
| GET | `/reports/daily-export?date=` | file bytes |

`DashboardOverview`: `{counts: {customers, leads, quotations, test_rides}, quotations_by_status, leads_by_status, trend: [{month, quotations, accepted}], team?: [{user_id, name, quotations, accepted, follow_ups_due}], financials?: {revenue, average_quotation, total_discount}}`.
`team` is returned to Owners and Heads of Sales; `financials` **only** to Owners.

### Notifications

| Method | Path | Response `data` |
|---|---|---|
| GET | `/notifications?limit=30` | `{items: [{id, type, title, body, link?, read_at?, created_at}], unread: number}` |
| POST | `/notifications/{id}/read` | `null` |
| POST | `/notifications/read-all` | `{updated: number}` |

Each user sees only their own notifications.

### Single-showroom compatibility routes

Used when the frontend runs with `VITE_MULTI_TENANT=false`. A new backend may omit them if that mode is dropped.

`POST /auth/login`, `POST /auth/logout`, `GET /auth/me`, `POST /users/{id}/activate`, `POST /users/{id}/deactivate`, `PUT /users/{id}/role`.

## 4. Platform Admin — `/api/v1/admin`

Separate token audience and signing key from showroom tokens. MFA is required.

### Authentication

| Method | Path | Request | Response `data` |
|---|---|---|---|
| POST | `/auth/login` | `{email, password}` | `{mfa_required: true, mfa_token}` or `{enrollment_required: true, enroll_token}` |
| POST | `/auth/mfa/enroll/start` | `{enroll_token}` | `{otpauth_uri, secret_display}` |
| POST | `/auth/mfa/enroll/confirm` | `{enroll_token, code}` | `AdminTokens & {recovery_codes: string[]}` (shown once) |
| POST | `/auth/mfa/verify` | `{mfa_token, code}` or `{mfa_token, recovery_code}` | `AdminTokens` |
| POST | `/auth/refresh` | refresh cookie or `{refresh_token}` | `AdminTokens` |
| POST | `/auth/logout` · `/auth/logout-all` | — | `null` / `{sessions_ended}` |
| GET | `/auth/sessions` | — | `[{id, created_at, last_used_at, ip?, user_agent?, current}]` |
| POST | `/auth/sessions/{id}/revoke` | — | `null` |

`AdminTokens`: `{access_token, expires_in, refresh_token?}`.

### Overview

| Method | Path | Response `data` |
|---|---|---|
| GET | `/me` | `{id, email, full_name, mfa_enabled}` |
| GET | `/dashboard` | `{showrooms: {total, active, suspended, provisioning, failed}, subscriptions: {...by status}, pending_legal_requests}` |
| GET | `/activity?page=&page_size=` | paginated `[{id, actor, action, target_type, target_id, summary, at}]` |

### Showrooms

| Method | Path | Request | Notes |
|---|---|---|---|
| GET | `/showrooms?status=&search=&page=` | — | paginated `ShowroomSummary` |
| POST | `/showrooms` | `{name, slug?, owner_email, owner_name?, plan_code?, legal_identity?}` | Creates the showroom, queues provisioning, emails the Owner invitation; `202`-style response with provisioning state |
| GET | `/showrooms/{id}/overview` | — | `{showroom, provisioning: {state, attempts, last_error_code?}, owners, staff_usage, subscription}` (no credentials, no business data) |
| POST | `/showrooms/{id}/owner-invitation` | `{email?}` | Re-sends or replaces the Owner invitation |
| POST | `/showrooms/{id}/suspend` | `{reason}` | |
| POST | `/showrooms/{id}/reactivate` | — | |
| POST | `/showrooms/{id}/database/retry` | — | Resumes provisioning from the failed state |
| PUT | `/showrooms/{id}/subscription` | `{plan_code}` | |
| PUT | `/showrooms/{id}/subscription/status` | `{status, grace_until?, reason?}` | |
| GET / PUT | `/showrooms/{id}/legal-identity` | `{legal_name, gstin?, address}` | |

### Plans and subscriptions

| Method | Path | Request |
|---|---|---|
| GET | `/plans` | — |
| POST | `/plans` | `{code, name, price, description?}` |
| PATCH | `/plans/{code}` | `{name?, price?, description?, is_active?}` |
| GET | `/plans/{code}/entitlements` | → `{features: {[key]: boolean \| number}, catalogue: [{key, kind, label, default}]}` |
| PUT | `/plans/{code}/entitlements` | `{features: {[key]: boolean \| number}}` — unknown keys refused; limits must be non-negative integers |
| GET | `/subscriptions?status=&page=` | paginated |

### Legal identity requests

| Method | Path | Request |
|---|---|---|
| GET | `/legal-identity-requests?status=PENDING` | — |
| POST | `/legal-identity-requests/{id}/approve` | `{note?}` |
| POST | `/legal-identity-requests/{id}/reject` | `{reason}` |

## 5. External services the frontend calls directly

| Use | Variable | Note |
|---|---|---|
| Speech-to-text for voice quotations | server-side key only | The current frontend uses a third-party gateway; QuickQuotation must use its own provider account, called from the backend, never with a key in the browser |
| Supabase client | `VITE_SUPABASE_URL`, `VITE_SUPABASE_PUBLISHABLE_KEY` | Present in the template; no QuickQuotation requirement depends on it. Recommended for removal |

## 6. Compatibility notes for an independent backend

- Keep the envelope, error codes and status enumerations exactly; the frontend branches on them.
- Money as strings; the frontend does not do authoritative arithmetic.
- `invitation_token` in responses is a development convenience only and must be disabled in production.
- Contract changes are versioned under a new prefix (`/api/v2`) rather than altered in place.
