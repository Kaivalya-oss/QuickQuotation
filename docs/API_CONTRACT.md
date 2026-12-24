# API Contract Specification

This is the HTTP interface specification for QuickQuotation. It defines the contract between the showroom frontend, the platform admin frontend, and the backend API services.

> **Provenance Notice:** The frontend itself is registered in [OWNERSHIP_PROVENANCE.md](OWNERSHIP_PROVENANCE.md). Documenting the interface it expects does not approve reusing its code.

Every requirement and endpoint in this document is explicitly marked with its status:
* **`[CONFIRMED]`**: Matches verified frontend expectations or approved product requirements.
* **`[PROPOSED]`**: Recommended contract addition awaiting formal review. Not a verified frontend requirement.
* **`[OPEN DECISION]`**: Interface detail subject to final product decision.
* **`[PLANNED – Dec 2026]`**: Agreed, but not built yet. Waits for the WhatsApp Business account (end of December 2026).
* **`[NOT BUILT]`**: Described here, but not in the code and not scheduled.

Sections 2–5 describe the main rules. **Section 6 lists every endpoint the code serves**, generated from the code on 20 Dec 2026; where they differ, section 6 is what is built.

---

## 1. Conventions & Invariants

### 1.1 Base Paths

| Prefix | Served to | Required Token |
|---|---|---|
| `/api/v1/showroom/...` | Showroom app: accounts, team, plan, templates, settings | Showroom Bearer access token |
| `/api/v1/...` | Showroom app: business data (customers, quotations, leads, inventory) | Showroom Bearer access token |
| `/api/v1/admin/...` | Platform Admin app only (independent domain/origin) | Admin Bearer access token |
| `/api/v1/webhooks/...` | Public webhook receivers (Meta WhatsApp Cloud API) | Meta signature verification |

Configured in the frontends via `VITE_API_BASE_URL` and `VITE_ADMIN_API_BASE_URL`.

### 1.2 Authentication & Tenant Resolution
* `Authorization: Bearer <access_token>`.
* **Tenant Isolation Invariant:** The showroom is identified **strictly by the server-side session** encoded in the verified token. Any showroom ID present in a request path, query string, or body is **never** used as authority to access or modify that showroom.

### 1.3 Uniform Envelope & Error Format
Every JSON response conforms to a standard envelope.

#### Success Response
```json
{
  "success": true,
  "data": { ... }
}
```

#### Error Response
```json
{
  "success": false,
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "Human-readable explanation safe for user display.",
    "details": null
  }
}
```

* **Security Invariant:** `message` must never contain raw database driver text, SQL syntax, stack traces, internal IP addresses, or secrets.
* `details` is `null`, a key-value object, or a list of field validation errors:
  `[{ "loc": ["body", "email"], "msg": "Invalid email address format", "type": "value_error" }]`.
* **Binary Responses & Error Exceptions:** Endpoints returning binary streams (PDF documents, Excel exports, CSVs, logo image files) return the raw bytes with proper `Content-Type` (e.g., `application/pdf`) and `Content-Disposition` headers upon **HTTP 200 OK**. However, if an error occurs (such as 403 Forbidden, 404 Not Found, or 500 Internal Error), the endpoint **must return application/json using the standard error envelope**.

### 1.4 Pagination Conventions
All paginated list endpoints take 1-based query parameters with strict bounds:
* `page`: integer $\ge 1$ (default: `1`).
* `page_size`: integer between `1` and `100` (default: `20`, maximum: `100`).

Standard Paginated Response `data`:
```json
{
  "items": [ ... ],
  "total": 132,
  "page": 1,
  "page_size": 20,
  "pages": 7
}
```

### 1.5 Standard Error Codes

| HTTP Status | Error Code (`code`) | Meaning & Handling |
|---|---|---|
| 400 | `BAD_REQUEST` | Malformed request or semantic error. |
| 401 | `UNAUTHORIZED` | Missing or invalid authentication token. |
| 401 | `TOKEN_EXPIRED` | Access token expired; frontend should refresh or prompt re-login. |
| 401 | `SESSION_REVOKED` | Session was terminated; return to sign-in screen immediately. |
| 403 | `FORBIDDEN` | Authenticated user lacks required role or ownership. |
| 403 | `PLAN_FEATURE_NOT_INCLUDED` | Feature is denied by the showroom's subscription plan. |
| 403 | `PLAN_STAFF_LIMIT` | Staff limit reached (`details: { limit: 10, count: 10 }`). |
| 403 | `WHATSAPP_MONTHLY_QUOTA_EXHAUSTED` | The month's allowance is used up and no message credits are left. `EMAIL_MONTHLY_QUOTA_EXHAUSTED` is the same for email. |
| 403 | `SHOWROOM_SUSPENDED` | Showroom administratively suspended. |
| 403 | `SHOWROOM_READ_ONLY` | Showroom in read-only state (e.g. post-grace cancellation). |
| 403 | `SHOWROOM_NOT_READY` | Hosted database provisioning is not yet complete. |
| 404 | `NOT_FOUND` | Resource does not exist or belongs to another showroom. |
| 409 | `CONFLICT` | Business-state conflict (e.g., invalid status transition, duplicate entity). |
| 409 | `DUPLICATE` | Uniqueness constraint violation (e.g., duplicate brand/model name). |
| 409 | `INVENTORY_UNAVAILABLE` | Unit already reserved by a concurrent transaction. |
| 412 | `PRECONDITION_FAILED` | `If-Match` strong ETag does not match current server version (stale edit attempt). |
| 422 | `VALIDATION_ERROR` | Request payload failed schema validation; field errors inline. |
| 429 | `RATE_LIMITED` | Rate limit exceeded; check `Retry-After` header. |
| 5xx | `INTERNAL_ERROR` | Internal server error; generic sanitized message returned. |

---

## 2. Showroom Accounts & Management (`/api/v1/showroom`)

### 2.1 Sign-In, Sessions & Invitations

| Method | Path | Status | Roles | Request Body | Response `data` |
|---|---|---|---|---|---|
| `POST` | `/auth/login` | `[CONFIRMED]` | Public | `{ "email": "...", "password": "..." }` | `PlatformTokens` |
| `POST` | `/auth/logout` | `[CONFIRMED]` | Authenticated | — | `null` |
| `POST` | `/auth/logout-all` | `[CONFIRMED]` | Authenticated | — | `{ "sessions_ended": 3 }` |
| `POST` | `/auth/refresh` | `[CONFIRMED]` | Public | `{ "refresh_token": "..." }` (or Cookie) | `PlatformTokens` |
| `POST` | `/invitations/accept` | `[CONFIRMED]` | Public | `{ "token": "...", "password": "...", "full_name": "..." }` | `PlatformTokens` |

#### `PlatformTokens` Schema
```json
{
  "access_token": "eyJhbGciOiJIUzI1NiIs...",
  "token_type": "bearer",
  "expires_in": 900,
  "refresh_token": "rt_8f1c29e...",
  "user": {
    "id": "c4b93198-d421-411a-821e-128a1e50529a",
    "email": "owner@apexmotors.in",
    "full_name": "Rajesh Kumar"
  },
  "active_tenant": {
    "tenant_id": "a189f712-4f32-491a-9f1e-221098412891",
    "name": "Yamaha Apex Motors",
    "role": "OWNER",
    "membership_id": "m_10293841",
    "status": "ACTIVE"
  },
  "tenants": [
    {
      "tenant_id": "a189f712-4f32-491a-9f1e-221098412891",
      "name": "Yamaha Apex Motors",
      "role": "OWNER"
    }
  ]
}
```

* **Invitation Security Invariants:**
  * Invitations expire after **72 hours** (`[PROPOSED]`).
  * Tokens are single-use cryptographically random 256-bit strings stored as SHA-256 hashes in `tenant_memberships`.
  * Re-inviting a user immediately invalidates prior invitation tokens.
  * Tokens are never returned in production API responses; delivered strictly via platform email.

### 2.2 Team Management & Staff Limits

| Method | Path | Status | Permitted Roles | Notes |
|---|---|---|---|---|
| `GET` | `/tenants/current/members` | `[CONFIRMED]` | Owner, Head of Sales | Lists showroom staff. |
| `POST` | `/tenants/current/invitations` | `[CONFIRMED]` | Owner (all roles), Head of Sales (Salesperson only) | Enforces staff limit. Rejects with `PLAN_STAFF_LIMIT` if full. Head of Sales holds full invitation rights within Salesperson scope. |
| `POST` | `/tenants/current/members/{id}/deactivate` | `[CONFIRMED]` | Owner, Head of Sales (Salesperson only) | Deactivates member; immediately terminates active sessions. Last Owner cannot be deactivated. |
| `POST` | `/tenants/current/members/{id}/reactivate` | `[CONFIRMED]` | Owner, Head of Sales (Salesperson only) | Subject to current plan staff limit. Head of Sales can reactivate Salespersons. |
| `PUT` | `/tenants/current/members/{id}/role` | `[CONFIRMED]` | Owner | Role modification. Nobody may modify their own role. |
| `GET` | `/staff-usage` | `[CONFIRMED]` | Owner, Head of Sales | `{ "count": 8, "limit": 10, "over_limit": false }`. |

### 2.3 WhatsApp Onboarding & Template Management

None of this section is built yet: connecting a showroom's WhatsApp account and its templates waits for the WhatsApp Business account (end of December 2026). Until then, WhatsApp sends go to a sandbox outside production and are refused in production.

| Method | Path | Status | Roles | Request Body | Response `data` |
|---|---|---|---|---|---|
| `POST` | `/whatsapp/connect` | `[PLANNED – Dec 2026]` | Owner | `{ "code": "...", "waba_id": "...", "phone_number_id": "..." }` | `WhatsAppAccountStatus` |
| `GET` | `/whatsapp/status` | `[PLANNED – Dec 2026]` | Owner, Head of Sales | — | `WhatsAppAccountStatus` |
| `POST` | `/whatsapp/disconnect` | `[PLANNED – Dec 2026]` | Owner | — | `{ "status": "DISCONNECTED" }` |
| `GET` | `/templates` | `[PLANNED – Dec 2026]` | Owner, Head of Sales | — | `TemplateSummary[]` |
| `POST` | `/templates/sync` | `[PLANNED – Dec 2026]` | Owner, Head of Sales | — | `{ "synced": 2, "templates": [...] }` |

#### `WhatsAppAccountStatus` Schema
```json
{
  "connected": true,
  "waba_id": "109283746192837",
  "phone_number_id": "104928174829102",
  "display_phone_number": "+91 98765 43210",
  "verified_name": "Yamaha Apex Motors",
  "quality_rating": "GREEN",
  "billing_arrangement": "EXTENDED_CREDIT",
  "current_usage": {
    "period": "2026-11",
    "limit": 300,
    "consumed": 142,
    "reserved": 1,
    "remaining": 157,
    "resets_at": "2026-12-01T00:00:00Z"
  }
}
```

---

## 3. Business Data API (`/api/v1`)

### 3.1 Customer Management

| Method | Path | Status | Permitted Roles | Scoping Rules & Notes |
|---|---|---|---|---|
| `GET` | `/customers` | `[CONFIRMED]` | All | Salespersons see only customers they created, hold leads for, or quoted. |
| `GET` | `/customers/{id}` | `[CONFIRMED]` | All | Returns 404 if out of salesperson's scope. |
| `POST` | `/customers` | `[CONFIRMED]` | All | `{ "name": "...", "phone": "+91...", "whatsapp_consent": true }`. |
| `PUT` | `/customers/{id}` | `[CONFIRMED]` | All (scoped) | Salesperson may edit if unassigned or handled by them. |
| `DELETE`| `/customers/{id}` | `[CONFIRMED]` | **Owner Only** | **Permanent erase** (approved): the customer's personal details and quotation PDFs are deleted for good; their quotations keep only the figures. `GET /customers/{id}/deletion` previews what will go. Allowed while the showroom is read-only. Salespersons and Heads of Sales cannot delete customers. |

### 3.2 Vehicle Catalogue & Inventory

| Method | Path | Status | Roles | Notes |
|---|---|---|---|---|
| `GET` | `/catalog/brands` · `/models` · `/accessories` | `[CONFIRMED]` | All | Read catalogue. |
| `POST` | `/catalog/brands` · `/models` | `[CONFIRMED]` | Owner, Head of Sales | Duplicates return `409 DUPLICATE`. |
| `GET` | `/vehicles` · `/vehicles/{id}` | `[CONFIRMED]` | All | Vehicle variants and prices. |
| `POST` | `/vehicles` · `PUT /vehicles/{id}` | `[CONFIRMED]` | Owner, Head of Sales | Create / update variants. |
| `POST` | `/inventory` · `PUT /inventory/{id}` | `[CONFIRMED]` | Owner, Head of Sales | Manage physical stock. |
| `POST` | `/inventory/{id}/reserve` | `[CONFIRMED]` | All | Reserves chassis unit. Concurrency: `SELECT FOR UPDATE`. Returns `409 INVENTORY_UNAVAILABLE` if already held. |
| `POST` | `/inventory/{id}/release` | `[CONFIRMED]` | All | Releases reservation. Allowed by reserver, inventory manager, or Owner. |

### 3.3 Quotations, In-Place Editing & Historical Audit Architecture

* **Confirmed In-Place Editing Model `[CONFIRMED]`:** Issued quotations remain editable in place without minting commercial revisions.
* **Separation of Operational Events:**
  1. **Quotation Issuance:** Transitions to `ISSUED` with timestamp `issued_at`, renders initial PDF document, captures issuance snapshot.
  2. **Message Dispatch:** Transitions to `SENT` with timestamp `dispatched_at`, provider message ID `wamid`, linking the preserved PDF document.
  3. **Message Delivery:** Delivery history receives `DELIVERED` status via webhook with timestamp `delivered_at` (`meta_timestamp`).
  4. **Quotation Acceptance:** Customer commits to purchase; quotation transitions to `ACCEPTED` with timestamp `accepted_at`, capturing acceptance snapshot.
  5. **In-Place Mutation:** Updates latest state, increments `version`, logs atomic `quotation_audit_events`.

| Method | Path | Status | Roles | Description |
|---|---|---|---|---|
| `POST` | `/quotations` | `[CONFIRMED]` | All | Creates a new quotation in `DRAFT`. |
| `GET` | `/quotations` | `[CONFIRMED]` | All (scoped) | Paginated list. Salespersons access their own permitted quotations. Returns latest state and `version`. |
| `GET` | `/quotations/{id}` | `[CONFIRMED]` | Owner (all), Salesperson (own permitted quotations), Head of Sales (own permitted `[CONFIRMED]`, all `[OPEN DECISION]`) | Full quotation details with options and latest pricing. Response includes strong `ETag: "12"` header and `version` integer. Strictly blocked with `HTTP 500` (`AUDIT_INTEGRITY_COMPROMISED` / `CHECKPOINT_HASH_COLLISION` / `DATABASE_ROLLBACK_DETECTED`) if local audit-chain corruption, invalid checkpoint signature, hash divergence, or database rollback is detected. |
| `PUT` | `/quotations/{id}` | `[CONFIRMED]` (In-place edit) | Owner (all), Salesperson (own permitted quotations), Head of Sales (own permitted `[CONFIRMED]`, all `[OPEN DECISION]`) | **In-place edit of quotation** (allowed on `DRAFT`, `ISSUED`, `SENT`). Requires strong `If-Match: "12"` header. Atomically commits mutation and logs append-only `quotation_audit_events`. Returns `412 PRECONDITION_FAILED` if stale version. |
| `POST` | `/quotations/{id}/issue` | `[PROPOSED]` | Owner (all), Salesperson (own permitted quotations), Head of Sales (own permitted `[CONFIRMED]`, all `[OPEN DECISION]`) | Transitions draft to `ISSUED`. Captures initial state snapshot, generates first preserved PDF in `quotation_documents`, and commits an atomic `DOCUMENT_GENERATED` audit event binding the stored byte digest. |
| `GET` | `/quotations/{id}/audit-events` | `[PROPOSED]` | Owner (all), Salesperson (own permitted quotations), Head of Sales (own permitted `[CONFIRMED]`, all `[OPEN DECISION]`) | Chronological append-only audit trail (`sequence_number`, `actor_role`, `operation_type`, `commercial_data`, `customer_id`, `change_reason`, `source`, `timestamp`). Includes `DOCUMENT_GENERATED` events binding PDF documents to state snapshots. |
| `GET` | `/quotations/{id}/historical-state`| `[PROPOSED]`| Owner (all), Salesperson (own permitted quotations), Head of Sales (own permitted `[CONFIRMED]`, all `[OPEN DECISION]`) | Reconstructs exact quotation state at a target UTC timestamp (`?timestamp=2026-11-28T15:15:00Z`). In Degraded Mode, returns `verification_status: "UNCHECKPOINTED_LOCAL_ONLY"` with non-authoritative warning banner. Aborts with `500 INTERNAL_ERROR` (`AUDIT_INTEGRITY_COMPROMISED`) if sequence gap or hash corruption detected. Formal dispute certification returns `503 Service Unavailable` (`CHECKPOINT_VERIFICATION_UNAVAILABLE`) if external checkpoints are unreachable. Never silently returns incomplete or unverified state. |
| `GET` | `/quotations/{id}/documents` | `[PROPOSED]` | Owner (all), Salesperson (own permitted quotations), Head of Sales (own permitted `[CONFIRMED]`, all `[OPEN DECISION]`) | Lists preserved PDF documents generated for this quotation (`document_id`, `generated_at`, `content_hash`, `channel`, `dispatched_at`). |
| `GET` | `/quotations/{id}/documents/{doc_id}/pdf` | `[CONFIRMED]` | Owner (all), Salesperson (own permitted quotations), Head of Sales (own permitted `[CONFIRMED]`, all `[OPEN DECISION]`) | Downloads preserved historical static PDF binary stream (`application/pdf`) for standard operational showroom workflow. Validated against stored `content_hash` (SHA-256). Strictly blocked (`HTTP 500 AUDIT_INTEGRITY_COMPROMISED`) if local audit-chain corruption, invalid checkpoint signature, hash divergence, or database rollback is detected. |
| `GET` | `/quotations/{id}/documents/{doc_id}/uncertified-export` | `[PROPOSED]` | Owner (all), Salesperson (own permitted quotations), Head of Sales (own permitted `[CONFIRMED]`, all `[OPEN DECISION]`) | Dedicated uncertified historical export route (`application/pdf`). Permitted during unanchored exposure windows or pending WORM replication. Emits PDF watermarked `"UNCERTIFIED DRAFT - UNANCHORED AUDIT TRAIL"` with response header `X-Quotation-Audit-Certification: UNANCHORED_EXPOSURE_WINDOW`. Strictly blocked (`HTTP 500 AUDIT_INTEGRITY_COMPROMISED`) if local audit-chain corruption, invalid checkpoint signature, hash divergence, or database rollback is detected. |
| `GET` | `/quotations/{id}/documents/{doc_id}/certified-export` | `[PROPOSED]` | Owner (all), Salesperson (own permitted quotations), Head of Sales (own permitted `[CONFIRMED]`, all `[OPEN DECISION]`) | Downloads certified historical document package with cryptographic proof. Strictly requires `INDEPENDENTLY_ARCHIVED` status in verified immutable WORM storage. Verifies raw stored PDF bytes match stored `content_hash` and `DOCUMENT_GENERATED` audit event before emission. If WORM replication is pending (e.g., `SIGNED_AND_PERSISTED`), returns `HTTP 425 Too Early` (`CERTIFICATION_PENDING_WORM_ARCHIVE`). Returns `HTTP 503 Service Unavailable` (`CHECKPOINT_VERIFICATION_UNAVAILABLE`) if external ledger is unreachable. Strictly blocked (`HTTP 500 AUDIT_INTEGRITY_COMPROMISED` / `DOCUMENT_HASH_MISMATCH`) if integrity compromise is detected. Never silently emits an uncertified or watermarked document. |
| `GET` | `/quotations/{id}/pdf` | `[CONFIRMED]` | Owner (all), Salesperson (own permitted quotations), Head of Sales (own permitted `[CONFIRMED]`, all `[OPEN DECISION]`) | Serves latest PDF rendered for the current quotation state. Strictly blocked with `HTTP 500 AUDIT_INTEGRITY_COMPROMISED` (or `CHECKPOINT_HASH_COLLISION` / `DATABASE_ROLLBACK_DETECTED`) if local audit-chain corruption, invalid checkpoint signature, hash divergence, or database rollback is detected. |
| `GET` | `/quotations/compare/pdf?ids=a,b`| `[NOT BUILT]` | Owner (all), Salesperson (own permitted quotations), Head of Sales (own permitted `[CONFIRMED]`, all `[OPEN DECISION]`) | Side-by-side comparison summary PDF. |
| `PUT` | `/quotations/{id}/discounts` | `[CONFIRMED]` | Owner (all), Salesperson (own permitted quotations), Head of Sales (own permitted `[CONFIRMED]`, all `[OPEN DECISION]`) | Modify discounts in place. Atomically increments `version` and logs audit event. |
| `PUT` | `/quotations/{id}/status` | `[CONFIRMED]` | Owner (all), Salesperson (own permitted quotations), Head of Sales (own permitted `[CONFIRMED]`, all `[OPEN DECISION]`) | Transitions status (`ACCEPTED`, `REJECTED`, `CANCELLED`). Transitions to `ACCEPTED` record `accepted_at`, `accepted_at_version`, `accepted_document_id`, and capture immutable acceptance snapshot. |
| `POST` | `/quotations/{id}/send-whatsapp`| `[CONFIRMED]` | Owner (all), Salesperson (own permitted quotations), Head of Sales (own permitted `[CONFIRMED]`, all `[OPEN DECISION]`) | Queues the quotation for WhatsApp. **Takes no request body**: only the `Idempotency-Key` header; the recipient is the customer's phone on record. Enforces idempotency and the monthly allowance. Sandbox only until the WhatsApp account is connected (Dec 2026). |
| `POST` | `/quotations/{id}/send-email` | `[CONFIRMED]` | Owner (all), Salesperson (own permitted quotations), Head of Sales (own permitted `[CONFIRMED]`, all `[OPEN DECISION]`) | Dispatches quotation via transactional email. Attaches `document_id`. |

#### Quotation In-Place Edit Request (`PUT /api/v1/quotations/{id}`)
```http
PUT /api/v1/quotations/1042 HTTP/1.1
Authorization: Bearer <access_token>
If-Match: "2"
X-Correlation-ID: req_9812401823901
Content-Type: application/json

{
  "change_reason": "Customer negotiated additional helmet and festive discount",
  "payment_mode": "CASH",
  "valid_until": "2026-12-05",
  "options": [
    {
      "position": 1,
      "variant_id": "v_109283",
      "offer_discount": 2500.00,
      "accessories_total": 4500.00
    }
  ]
}
```

#### Optimistic Concurrency Stale Version Response (`HTTP 412 Precondition Failed`)
```json
{
  "success": false,
  "error": {
    "code": "STALE_VERSION",
    "message": "Quotation has been modified by another user. Please review changes and re-apply.",
    "details": {
      "stale_version": 2,
      "current_server_version": 3,
      "last_modified_at": "2026-11-28T10:45:12Z",
      "last_modified_by_membership_id": "m_10293841"
    }
  }
}
```

* **Frontend Concurrency Conflict Resolution Workflow:**
  1. Frontend catches `HTTP 412 Precondition Failed` with error code `STALE_VERSION`.
  2. Frontend queries `GET /api/v1/quotations/{id}` to fetch the current authoritative server state and new strong `ETag`.
  3. Frontend performs a three-way field comparison (base version, local pending changes, and current server version) and opens a reconciliation dialog.
  4. **Strict Financial Overwrite Prohibition:** **The frontend and API must NEVER silently overwrite financial fields** (ex-showroom price, discounts, accessories total, insurance fees, or final on-road price). Financial adjustments must be explicitly re-approved and re-submitted by the salesperson.

#### Historical State Reconstruction Response (`GET /api/v1/quotations/{id}/historical-state?timestamp=...`)
```http
GET /api/v1/quotations/1042/historical-state?timestamp=2026-11-28T15:15:00.000000Z HTTP/1.1
Authorization: Bearer <access_token>
```

```json
{
  "success": true,
  "data": {
    "quotation_id": "1042",
    "as_of_timestamp": "2026-11-28T15:15:00.000000Z",
    "as_of_sequence_number": 20,
    "quotation_version": 4,
    "status": "ACCEPTED",
    "verification_status": "FULLY_VERIFIED",
    "checkpoint_verified": true,
    "local_verified_through_sequence": 20,
    "externally_verified_through_sequence": 20,
    "latest_local_sequence": 20,
    "unanchored_event_count": 0,
    "worm_archive_status": "INDEPENDENTLY_ARCHIVED",
    "customer": {
      "id": "c_90812301",
      "name": "[REDACTED_CUSTOMER]",
      "phone": "[REDACTED_CUSTOMER]",
      "customer_data_redacted": true,
      "erasure_method": "CRYPTO_SHREDDED",
      "erasure_lifecycle_state": "DESTROYED",
      "plaintext_recoverable": false
    },
    "commercial_data": {
      "variant_id": "v_ather_450x_gen3",
      "ex_showroom_price": 145000.00,
      "offer_discount": 2500.00,
      "accessories_total": 4500.00,
      "insurance_amount": 6200.00,
      "rto_amount": 8500.00,
      "on_road_price": 161700.00,
      "payment_mode": "FINANCE"
    }
  }
}
```

#### Partially Verified Prefix Response (Sequences 1–20 Anchored, 21–24 Locally Verified)
```json
{
  "success": true,
  "data": {
    "quotation_id": "1042",
    "as_of_timestamp": "2026-11-28T15:30:00.000000Z",
    "as_of_sequence_number": 24,
    "quotation_version": 5,
    "status": "SENT",
    "verification_status": "PARTIALLY_VERIFIED_PREFIX",
    "checkpoint_verified": false,
    "local_verified_through_sequence": 24,
    "externally_verified_through_sequence": 20,
    "latest_local_sequence": 24,
    "unanchored_event_count": 4,
    "worm_archive_status": "PENDING_ARCHIVE",
    "warning": "Sequences 1 through 20 are externally anchored; sequences 21 through 24 are locally verified but externally unanchored. This record is not certified for formal dispute resolution.",
    "customer": {
      "id": "c_90812301",
      "name": "[REDACTED_CUSTOMER]",
      "phone": "[REDACTED_CUSTOMER]",
      "customer_data_redacted": true,
      "erasure_method": "CRYPTO_SHREDDED",
      "erasure_lifecycle_state": "DESTROYED",
      "plaintext_recoverable": false
    },
    "commercial_data": {
      "variant_id": "v_ather_450x_gen3",
      "ex_showroom_price": 145000.00,
      "offer_discount": 3000.00,
      "accessories_total": 4500.00,
      "insurance_amount": 6200.00,
      "rto_amount": 8500.00,
      "on_road_price": 161200.00,
      "payment_mode": "FINANCE"
    }
  }
}
```

#### Database Rollback Detected Failure Response (`HTTP 500 Internal Server Error`)
```json
{
  "success": false,
  "error": {
    "code": "DATABASE_ROLLBACK_DETECTED",
    "message": "Quotation database sequence regression detected. Showroom database latest sequence (18) is lower than the latest externally anchored checkpoint (20), indicating an unauthorized database restore to an older backup.",
    "details": {
      "latest_local_sequence": 18,
      "externally_verified_through_sequence": 20
    }
  }
}
```

#### External Checkpoint Hash Collision / Divergence (`HTTP 500 Internal Server Error`)
```json
{
  "success": false,
  "error": {
    "code": "CHECKPOINT_HASH_COLLISION",
    "message": "Cryptographic hash divergence detected. The local showroom event hash diverges from the externally signed checkpoint at sequence 20. History rewrite detected.",
    "details": {
      "sequence_number": 20,
      "local_event_hash": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
      "checkpoint_event_hash": "a1b2c3d4e5f67890123456789abcdef0123456789abcdef0123456789abcdef0"
    }
  }
}
```

#### Historical Integrity Compromised Failure Response (`HTTP 500 Internal Server Error`)
```json
{
  "success": false,
  "error": {
    "code": "AUDIT_INTEGRITY_COMPROMISED",
    "message": "Quotation historical integrity verification failed. This record cannot be certified as authentic. Please contact your platform administrator.",
    "details": null
  }
}
```

#### Document Content Hash Mismatch Response (`HTTP 500 Internal Server Error`)
```json
{
  "success": false,
  "error": {
    "code": "DOCUMENT_HASH_MISMATCH",
    "message": "Preserved PDF byte digest verification failed. The SHA-256 hash of the stored document does not match the cryptographic hash recorded in the quotation audit event. This document cannot be certified as authentic.",
    "details": {
      "quotation_id": "1042",
      "document_id": "doc_91823019",
      "expected_content_hash": "a1b2c3d4e5f67890123456789abcdef0123456789abcdef0123456789abcdef0",
      "actual_byte_hash": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    }
  }
}
```

#### Checkpoint Service Unavailable Response (`HTTP 503 Service Unavailable`)
```json
{
  "success": false,
  "error": {
    "code": "CHECKPOINT_VERIFICATION_UNAVAILABLE",
    "message": "The external checkpoint signing ledger is unreachable. Strict audit verification cannot be completed at this time.",
    "details": {
      "mode": "STRICT_AUDIT"
    }
  }
}
```

#### Certification Pending WORM Archive Response (`HTTP 425 Too Early`)
```json
{
  "success": false,
  "error": {
    "code": "CERTIFICATION_PENDING_WORM_ARCHIVE",
    "message": "Quotation milestone checkpoint is signed and persisted in the Control Plane database, but immutable WORM replication is currently in progress. Certified exports require independently archived WORM verification. Please retry shortly or request an uncertified export via /uncertified-export.",
    "details": {
      "quotation_id": "1042",
      "document_id": "doc_91823019",
      "verification_tier": "SIGNED_AND_PERSISTED",
      "worm_status": "PENDING"
    }
  }
}
```

#### Quotation Dispatch Request Headers & Body
```http
POST /api/v1/quotations/1042/send-whatsapp HTTP/1.1
Authorization: Bearer <access_token>
Idempotency-Key: quote-1042-dispatch-20261128-01
```

> **As built (20 Dec 2026):** `send-whatsapp` takes no body; the customer's phone on record is used. `send-email` takes an optional `{ "email": "..." }` to send to a different address. Delivery progress is read from `GET /quotations/{id}/messages`.

#### Dispatch Response (`HTTP 202 Accepted` / `HTTP 200 OK`)
```json
{
  "success": true,
  "data": {
    "dispatch_id": "job_98412093",
    "quotation_id": "1042",
    "quotation_version": 3,
    "document_id": "doc_91823019",
    "quotation_status": "SENT",
    "delivery_status": "PENDING",
    "idempotency_key": "quote-1042-dispatch-20261128-01",
    "created_at": "2026-11-28T10:30:00Z"
  }
}
```

* **Idempotency Guarantee & Boundary:** Presenting an identical `Idempotency-Key` for the same quotation returns the existing dispatch record without creating duplicate jobs inside QuickQuotation. **Internal idempotency does not guarantee exactly-once delivery through Meta.** If an outcome is unknown, the system must reconcile rather than blindly resend.

### 3.4 Leads, Follow-Ups & Test Rides

| Method | Path | Status | Permitted Roles | Authorization & Scoping Rules |
|---|---|---|---|---|
| `GET` | `/leads` | `[CONFIRMED]` | All (scoped) | Salespersons see only leads assigned to them (approved 30 Nov 2026); they don't see unassigned leads. |
| `POST` | `/leads` | `[CONFIRMED]` | All | Creates lead. A Salesperson's lead is always assigned to them (otherwise it would vanish from their view); managers may assign anyone or leave it unassigned. |
| `PUT` | `/leads/{id}/assign` | `[CONFIRMED]` | Owner, Head of Sales | Managers assign, reassign or unassign. Salespersons can't take leads, since they only see their own (approved 30 Nov 2026). Open follow-ups and test rides move with the lead. |
| `PUT` | `/leads/{id}/status` | `[CONFIRMED]` | All (scoped) | Transitions status (`NEW` → `CONTACTED` → `TEST_RIDE` → `BOOKED` → `LOST`). |
| `POST` | `/follow-ups` | `[CONFIRMED]` | All (scoped) | Schedules call, visit, or WhatsApp follow-up. |
| `POST` | `/follow-ups/{id}/complete` | `[CONFIRMED]` | All (scoped) | Marks completed with outcome notes. |
| `POST` | `/test-rides` | `[CONFIRMED]` | All (scoped) | Schedules vehicle test ride. |

---

## 4. Public Webhook API (`/api/v1/webhooks`) `[PLANNED – Dec 2026]`

Not built yet; comes with the WhatsApp Business account.

### 4.1 Meta WhatsApp Inbound Webhook

#### `GET /api/v1/webhooks/whatsapp`
* **Purpose:** Meta Webhook Challenge Verification.
* **Authentication:** Validates `hub.verify_token` against platform secret `WHATSAPP_WEBHOOK_VERIFY_TOKEN`.
* **Response:** Returns `hub.challenge` raw text if verified; HTTP 403 Forbidden otherwise.

#### `POST /api/v1/webhooks/whatsapp`
* **Purpose:** Inbound event receiver for delivery statuses (`sent`, `delivered`, `read`, `failed`), account quality updates, and customer opt-outs.
* **Security:** Validates `X-Hub-Signature-256` header against `HMAC_SHA256(request_body, META_APP_SECRET)`.
* **Execution Contract:**
  1. Validates HMAC signature. Unsigned/invalid requests rejected with `401 Unauthorized`.
  2. Inserts payload into `whatsapp_webhook_events` with unique `event_id` (`ON CONFLICT DO NOTHING`).
  3. Returns `HTTP 200 OK` within 50ms to satisfy Meta's webhook timeout SLA.
  4. Webhook worker picks up pending events asynchronously, routes them by `phone_number_id` to the owning showroom database, and updates `whatsapp_outbound_jobs` and `whatsapp_message_status_history`.

---

## 5. Platform Admin API (`/api/v1/admin`)

Runs under an independent process with dedicated credentials and signing keys.

| Method | Path | Status | Function |
|---|---|---|---|
| `POST` | `/auth/login` | `[CONFIRMED]` | Password verification → returns short-lived MFA challenge token. |
| `POST` | `/auth/mfa/verify` | `[CONFIRMED]` | Verifies 6-digit TOTP code or recovery code → issues `AdminTokens`. |
| `GET` | `/dashboard` | `[CONFIRMED]` | Platform metrics: showroom provisioning counts, subscription distribution. |
| `GET` | `/showrooms` | `[CONFIRMED]` | Paginated list of all platform showrooms and provisioning states. |
| `POST` | `/showrooms` | `[CONFIRMED]` | Creates showroom, triggers hosted DB provisioning, queues Owner invitation. |
| `POST` | `/showrooms/{id}/suspend` | `[CONFIRMED]` | Blocks showroom access immediately. |
| `POST` | `/showrooms/{id}/reactivate` | `[CONFIRMED]` | Lifts suspension. |
| `PUT` | `/plans/{code}/entitlements` | `[CONFIRMED]` | Edits feature grants and limits for a plan tier. |

---

## 6. Complete Endpoint List (from the code, 20 Dec 2026)

Every endpoint the two API processes serve, read from the code on 20 Dec 2026 (164 endpoints, plus `GET /health` on each process). "All" means Owner, Head of Sales and Salesperson. Endpoints that change data are refused while a showroom is read-only, except where noted. Lists return the paging envelope of §1.4; changes to quotations, leads, follow-ups and test rides need `If-Match` with the current version.

### Showroom sign-in, sessions and account

| Method | Path | Roles | What it does |
|---|---|---|---|
| `POST` | `/api/v1/showroom/auth/login` | Public | Signs in with email and password; returns access and refresh tokens. |
| `POST` | `/api/v1/showroom/auth/refresh` | Public | Swaps a refresh token for new tokens. |
| `POST` | `/api/v1/showroom/auth/logout` | Signed in | Ends this session. |
| `POST` | `/api/v1/showroom/auth/logout-all` | Signed in | Ends all of the user's sessions. |
| `GET` | `/api/v1/showroom/me` | Signed in | The signed-in user, their showrooms and their role in the current one. |
| `POST` | `/api/v1/showroom/tenants/select` | Signed in | Moves this session to another showroom the user is an active member of. |
| `POST` | `/api/v1/showroom/auth/password-reset` | Public | Emails a password-reset link if the address has an account (the reply is the same either way). |
| `POST` | `/api/v1/showroom/auth/password-reset/confirm` | Public | Sets a new password from a reset link and ends existing sessions. |
| `POST` | `/api/v1/showroom/invitations/accept` | Public | Accepts an invitation: sets the password and name, and signs in. |

### Team, plan and showroom setup

| Method | Path | Roles | What it does |
|---|---|---|---|
| `GET` | `/api/v1/showroom/tenants/current/members` | Owner, Head of Sales | Lists the showroom's staff. |
| `POST` | `/api/v1/showroom/tenants/current/invitations` | Owner, Head of Sales | Invites a staff member (Head of Sales may invite Salespersons only); refused when the staff limit is reached. |
| `POST` | `/api/v1/showroom/tenants/current/members/{member_id}/deactivate` | Owner, Head of Sales | Deactivates a member and ends their sessions; the last Owner can't be deactivated. |
| `POST` | `/api/v1/showroom/tenants/current/members/{member_id}/reactivate` | Owner, Head of Sales | Reactivates a member, within the staff limit. |
| `PUT` | `/api/v1/showroom/tenants/current/members/{member_id}/role` | Owner | Changes a member's role; nobody can change their own. |
| `GET` | `/api/v1/showroom/staff-usage` | Owner, Head of Sales | Staff count against the plan's limit. |
| `GET` | `/api/v1/showroom/entitlements` | All | What the showroom's plan (or trial) allows: features and limits. |
| `GET` | `/api/v1/showroom/subscription` | Owner | The showroom's plan, status, paid period and trial end. |
| `GET` | `/api/v1/showroom/tenants/current/setup-status` | All | Whether the showroom's database is ready. |
| `GET` | `/api/v1/showroom/tenants/current/database/health` | Owner, Head of Sales | Database health check for managers. |
| `GET` | `/api/v1/showroom/plans` | Owner | Plans on offer. With online payments on, each says what choosing it means today (pay, add months, move up, move down later) and what it costs. |
| `POST` | `/api/v1/showroom/plans/switch` | Owner | Moves to a cheaper plan when the paid period ends; nothing to pay now. |
| `DELETE` | `/api/v1/showroom/plans/switch` | Owner | Cancels that move, unless months on the new plan are already paid for. |
| `POST` | `/api/v1/showroom/plans/requests` | Owner | Asks the Platform Admin for a plan change. |
| `POST` | `/api/v1/showroom/plans/requests/{request_id}/withdraw` | Owner | Withdraws a pending plan-change request. |

### Online payments and message credits

Only the background jobs service asks the payment provider whether an order was paid, and only it can change a
subscription or add credits. A payment that no longer fits (`ATTENTION`) waits for the Platform Admin.

| Method | Path | Roles | What it does |
|---|---|---|---|
| `POST` | `/api/v1/showroom/payments/orders` | Owner; Head of Sales for credits | Starts a payment for a plan (`plan_code`, `months`) or `credits`. `amount` is what the page showed; a different price is refused (`PRICE_CHANGED`). |
| `GET` | `/api/v1/showroom/payments/orders/{order_id}` | Owner; Head of Sales for credits | The order's status: `CREATED`, `DONE`, `EXPIRED`, `ATTENTION` or `RESOLVED`. |
| `POST` | `/api/v1/showroom/payments/orders/{order_id}/check` | Owner; Head of Sales for credits | Asks for the order to be checked next, after the payment page closes. |
| `POST` | `/api/v1/showroom/payments/orders/{order_id}/pretend` | Owner; Head of Sales for credits | Development only: pays a test order. 404 with a real provider. |
| `GET` | `/api/v1/showroom/credits` | Owner, Head of Sales | This month's allowance and month-end estimate, credits left, the credit price and past purchases. |

### Legal identity

| Method | Path | Roles | What it does |
|---|---|---|---|
| `GET` | `/api/v1/showroom/legal-identity` | Owner | The showroom's legal name, address, GSTIN and similar details printed on quotations. |
| `GET` | `/api/v1/showroom/legal-identity/change-requests` | Owner | The Owner's change requests and their outcome. |
| `POST` | `/api/v1/showroom/legal-identity/change-requests` | Owner | Asks the Platform Admin to change the legal details. |
| `POST` | `/api/v1/showroom/legal-identity/change-requests/{request_id}/withdraw` | Owner | Withdraws a pending change request. |

### Quotation PDF settings

| Method | Path | Roles | What it does |
|---|---|---|---|
| `GET` | `/api/v1/showroom/pdf-settings` | Owner, Head of Sales | The quotation PDF's look: preset, colours, logo and text options. |
| `PUT` | `/api/v1/showroom/pdf-settings` | Owner, Head of Sales | Saves the PDF settings. |
| `POST` | `/api/v1/showroom/pdf-settings/restore-default` | Owner, Head of Sales | Back to a preset's defaults. |
| `POST` | `/api/v1/showroom/pdf-settings/logo` | Owner, Head of Sales | PNG or JPEG up to 1 MB. |
| `GET` | `/api/v1/showroom/pdf-settings/logo/{logo_id}` | Owner, Head of Sales | Downloads an uploaded logo. |
| `DELETE` | `/api/v1/showroom/pdf-settings/logo/{logo_id}` | Owner, Head of Sales | Deletes an uploaded logo for good. |
| `POST` | `/api/v1/showroom/pdf-settings/banner` | Owner, Head of Sales | The Dealer design's banner: PNG or JPEG up to 5 MB. Needs `pdf.advanced_branding`. |
| `GET` | `/api/v1/showroom/pdf-settings/banner/{banner_id}` | Owner, Head of Sales | Downloads an uploaded banner. |
| `DELETE` | `/api/v1/showroom/pdf-settings/banner/{banner_id}` | Owner, Head of Sales | Deletes an uploaded banner for good. |
| `PUT` | `/api/v1/showroom/pdf-settings/payment` | Owner | Bank and UPI details and the booking amount, printed by the Dealer design. Needs `pdf.advanced_branding`, except to clear them. |
| `POST` | `/api/v1/showroom/pdf-settings/preview` | Owner, Head of Sales | Renders a sample quotation with unsaved settings. |

### Customer reminders and messaging allowance

| Method | Path | Roles | What it does |
|---|---|---|---|
| `GET` | `/api/v1/showroom/customer-reminders` | Owner, Head of Sales | Settings for automatic quotation reminders to customers. |
| `PUT` | `/api/v1/showroom/customer-reminders` | Owner, Head of Sales | Saves the reminder settings. |
| `GET` | `/api/v1/public/reminders/{tenant_id}/{token}` | Public | Public page data for a customer's reminder link: what they're subscribed to. |
| `POST` | `/api/v1/public/reminders/{tenant_id}/{token}/stop` | Public | Stops the customer's automatic reminders (a button on the page, not the link itself, since mail scanners open links). |
| `GET` | `/api/v1/showroom/messaging/usage` | All | This month's allowance per channel, and the credits left. |

### Customers

| Method | Path | Roles | What it does |
|---|---|---|---|
| `GET` | `/api/v1/customers` | All | Lists customers (search, paging). Salespersons see only the customers they work with. |
| `GET` | `/api/v1/customers/{customer_id}` | All | One customer; 404 outside the caller's scope. |
| `POST` | `/api/v1/customers` | All | Adds a customer (name, phone, and optional email, address, city, notes, WhatsApp consent and reminders). |
| `PUT` | `/api/v1/customers/{customer_id}` | All | Edits a customer. |
| `GET` | `/api/v1/customers/{customer_id}/deletion` | Owner | Preview of what deleting the customer would erase. |
| `DELETE` | `/api/v1/customers/{customer_id}` | Owner | Permanent. |

### Catalogue, vehicles and offers

| Method | Path | Roles | What it does |
|---|---|---|---|
| `GET` | `/api/v1/catalog/brands` | All | Lists brands. |
| `POST` | `/api/v1/catalog/brands` | Owner, Head of Sales | Adds a brand; duplicates are refused. |
| `GET` | `/api/v1/catalog/models` | All | Lists models, optionally for one brand. |
| `POST` | `/api/v1/catalog/models` | Owner, Head of Sales | Adds a model under a brand. |
| `GET` | `/api/v1/vehicles` | All | Lists vehicle variants with prices (search, model filter, paging). |
| `GET` | `/api/v1/vehicles/{variant_id}` | All | One variant with its model and brand. |
| `POST` | `/api/v1/vehicles` | Owner, Head of Sales | Adds a variant with its prices. |
| `PUT` | `/api/v1/vehicles/{variant_id}` | Owner, Head of Sales | Edits a variant and its prices (quotations already made keep theirs). |
| `DELETE` | `/api/v1/vehicles/{variant_id}` | Owner | Removes a variant from the catalogue (quotations keep their copy). |
| `GET` | `/api/v1/catalog/accessories` | All | Switched-off accessories are listed only for managers who ask for them (to switch them back on). |
| `POST` | `/api/v1/catalog/accessories` | Owner, Head of Sales | Adds an accessory, optionally limited to some variants. |
| `PUT` | `/api/v1/catalog/accessories/{accessory_id}` | Owner, Head of Sales | Quotations already made keep the name and price they were made with. |
| `GET` | `/api/v1/offers` | All | Lists offers. |
| `POST` | `/api/v1/offers` | Owner, Head of Sales | Adds an offer (amount or percentage, dates, variants). |
| `PUT` | `/api/v1/offers/{offer_id}` | Owner, Head of Sales | Quotations already made keep the discount they were made with. |

### Inventory

| Method | Path | Roles | What it does |
|---|---|---|---|
| `GET` | `/api/v1/inventory` | All | Lists stock units (vehicle and status filters, paging). |
| `GET` | `/api/v1/inventory/summary/{variant_id}` | All | Available, reserved and sold counts for one vehicle; unknown vehicle is 404. |
| `GET` | `/api/v1/inventory/{unit_id}` | All | One stock unit. |
| `POST` | `/api/v1/inventory` | Owner, Head of Sales | Adds a stock unit (chassis number, engine number, colour, arrival date). |
| `PUT` | `/api/v1/inventory/{unit_id}` | Owner, Head of Sales | Edits a stock unit's vehicle, chassis number, engine number, colour or arrival date. |
| `POST` | `/api/v1/inventory/{unit_id}/reserve` | All | Atomic: only one of several concurrent requests can reserve an available unit. |
| `POST` | `/api/v1/inventory/{unit_id}/release` | All | Releases a reservation. |
| `POST` | `/api/v1/inventory/{unit_id}/sell` | Owner, Head of Sales | Marks an available or reserved unit sold. |
| `POST` | `/api/v1/inventory/{unit_id}/unsell` | Owner, Head of Sales | Undoes a unit marked sold by mistake; it is available again. |
| `POST` | `/api/v1/inventory/import/check` | Owner, Head of Sales | Reads the file and reports every row. |
| `POST` | `/api/v1/inventory/import` | Owner, Head of Sales | Checks the file again, then adds the rows that pass. |
| `GET` | `/api/v1/inventory/import/template` | Owner, Head of Sales | An empty sheet with the right headings. |

### Quotations and sending

| Method | Path | Roles | What it does |
|---|---|---|---|
| `POST` | `/api/v1/quotations/{quotation_id}/send-email` | All | Queues the quotation PDF by email (Idempotency-Key header required; optional `email` to override the customer's address). |
| `POST` | `/api/v1/quotations/{quotation_id}/send-whatsapp` | All | Queues the quotation by WhatsApp (Idempotency-Key header required; no body). Sandbox only until the Meta account is connected. |
| `GET` | `/api/v1/quotations/{quotation_id}/messages` | All | Messages sent for the quotation, each with its status history. |
| `POST` | `/api/v1/quotations` | All | Creates a draft quotation; prices are worked out on the server. An `urgency` given here updates the customer's lead. |
| `GET` | `/api/v1/quotations` | All | Lists quotations (status, customer, search, paging). Salespersons see their own. |
| `GET` | `/api/v1/quotations/{quotation_id}` | All | One quotation with its options and latest pricing; ETag carries the version. |
| `PUT` | `/api/v1/quotations/{quotation_id}` | All | Edits a quotation in place (If-Match required). |
| `PUT` | `/api/v1/quotations/{quotation_id}/discounts` | All | Changes discounts with a reason (If-Match required). |
| `PUT` | `/api/v1/quotations/{quotation_id}/status` | All | Moves the quotation on: issue, mark sent, accept, reject, expire or cancel (If-Match required). |
| `GET` | `/api/v1/quotations/{quotation_id}/history` | All | The quotation's audit history. |
| `GET` | `/api/v1/quotations/{quotation_id}/discount-history` | All | Discount changes with who, when and why. |
| `GET` | `/api/v1/quotations/{quotation_id}/pdf` | All | Drafts render on the fly, marked DRAFT. |
| `GET` | `/api/v1/quotations/{quotation_id}/documents` | All | PDFs kept for the quotation (issued and sent copies). |
| `GET` | `/api/v1/quotations/{quotation_id}/documents/{document_id}/pdf` | All | Downloads a kept PDF, checked against its stored fingerprint. |

### Leads

| Method | Path | Roles | What it does |
|---|---|---|---|
| `GET` | `/api/v1/leads` | All | Lists leads (status, urgency, assignee, unassigned, customer, search, paging). Salespersons see only leads assigned to them. |
| `POST` | `/api/v1/leads` | All | Creates a lead for a customer. `urgency` says how soon they need the vehicle: `HOT` (within a week), `WARM` (within a month) or `COLD` (later). |
| `GET` | `/api/v1/leads/{lead_id}` | All | One lead with its customer and linked quotations. |
| `PUT` | `/api/v1/leads/{lead_id}` | All | Edits a lead's source, interested vehicle and notes (If-Match required). |
| `PUT` | `/api/v1/leads/{lead_id}/assign` | Owner, Head of Sales | Managers assign, reassign or unassign. |
| `PUT` | `/api/v1/leads/{lead_id}/status` | All | Moves a lead forward or marks it lost (If-Match required); Booked and Lost are final. |
| `POST` | `/api/v1/leads/{lead_id}/quotations` | All | Links one of the caller's visible quotations for the same customer to the lead. |
| `GET` | `/api/v1/leads/{lead_id}/activity` | All | The full history of the lead and its follow-ups and test rides, oldest first. |

### Follow-ups

| Method | Path | Roles | What it does |
|---|---|---|---|
| `GET` | `/api/v1/follow-ups` | All | Lists follow-ups (due today, overdue, upcoming; lead, status, assignee filters). |
| `POST` | `/api/v1/follow-ups` | All | Schedules a follow-up on a lead. |
| `GET` | `/api/v1/follow-ups/{follow_up_id}` | All | One follow-up, with its customer. |
| `POST` | `/api/v1/follow-ups/{follow_up_id}/complete` | All | Marks it done with an outcome, optionally scheduling the next one. |
| `POST` | `/api/v1/follow-ups/{follow_up_id}/cancel` | All | Cancels it with a reason. |
| `POST` | `/api/v1/follow-ups/{follow_up_id}/reschedule` | All | Closes this follow-up as RESCHEDULED (its original time is kept) and creates the replacement. |
| `POST` | `/api/v1/follow-ups/{follow_up_id}/missed` | All | Records that an overdue follow-up didn't happen. |
| `PUT` | `/api/v1/follow-ups/{follow_up_id}/assign` | Owner, Head of Sales | Managers hand an open follow-up to an active member (e.g. |
| `GET` | `/api/v1/follow-ups/{follow_up_id}/history` | All | This follow-up's history, including the follow-ups it was rescheduled from and to. |

### Test rides

| Method | Path | Roles | What it does |
|---|---|---|---|
| `GET` | `/api/v1/test-rides` | All | Lists test rides (day, status, lead, customer, assignee filters). |
| `POST` | `/api/v1/test-rides` | All | Books a test ride for a customer, optionally on a lead. |
| `GET` | `/api/v1/test-rides/{ride_id}` | All | One test ride, with its customer. |
| `POST` | `/api/v1/test-rides/{ride_id}/confirm` | All | Confirms a requested ride. |
| `POST` | `/api/v1/test-rides/{ride_id}/reschedule` | All | Moves an open ride to a new time. |
| `POST` | `/api/v1/test-rides/{ride_id}/complete` | All | Records how the ride went. |
| `POST` | `/api/v1/test-rides/{ride_id}/cancel` | All | Cancels the ride with a reason. |
| `PUT` | `/api/v1/test-rides/{ride_id}/assign` | Owner, Head of Sales | Managers hand an open test ride to an active member. |
| `GET` | `/api/v1/test-rides/{ride_id}/history` | All | The ride's history. |

### Notifications

| Method | Path | Roles | What it does |
|---|---|---|---|
| `GET` | `/api/v1/notifications` | All | The caller's notifications and unread count. |
| `POST` | `/api/v1/notifications/{notification_id}/read` | All | Marking read is allowed even while the showroom is read-only: it only changes the caller's own inbox. |
| `POST` | `/api/v1/notifications/read-all` | All | Marks all the caller's notifications read. |

### Dashboard, reports and insights

| Method | Path | Roles | What it does |
|---|---|---|---|
| `GET` | `/api/v1/dashboard/overview` | All | Dashboard figures for the caller's role. |
| `GET` | `/api/v1/reports/salesperson-activity` | All | Managers see everyone's row; a Salesperson sees only their own. |
| `GET` | `/api/v1/reports/salesperson-activity/export` | All | The salesperson activity report as a CSV or Excel file. |
| `GET` | `/api/v1/reports/quotations/export` | All | One row per quotation (main vehicle). |
| `GET` | `/api/v1/reports/daily-export` | All | The quotations export for one IST day (default today). |
| `GET` | `/api/v1/reports/leads/export` | All | Leads created in the period. |
| `GET` | `/api/v1/insights/quiet-leads` | All | Open leads with no activity for a while. |
| `GET` | `/api/v1/insights/funnel` | Owner, Head of Sales | How far the leads created in the period have got, where they were lost, and which sources convert. |
| `GET` | `/api/v1/insights/team-comparison` | Owner, Head of Sales | Each person's results on the leads created in the period and now assigned to them, and on the quotations they issued in it. |
| `GET` | `/api/v1/insights/response-time` | Owner, Head of Sales | How soon the leads created in the period were first contacted, what became of them, and by whom. |
| `GET` | `/api/v1/insights/follow-up-results` | Owner, Head of Sales | Whether the follow-ups due in the period were done, and on their day, and whether leads moved forward after. |
| `GET` | `/api/v1/insights/booking-forecast` | Owner, Head of Sales | Bookings so far this month, and how many more the open quotations are likely to bring. |
| `GET` | `/api/v1/insights/demand-stock` | Owner, Head of Sales | For each vehicle, customers quoted in the last 30 days and units available. |
| `GET` | `/api/v1/insights/discount-results` | Owner | Quotations issued in the period and how many were accepted, by discount given. |
| `GET` | `/api/v1/insights/stock-ageing` | Owner, Head of Sales | Unsold units by days since they arrived; units without an arrival date are counted apart. |

### Platform Admin: sign-in and sessions

| Method | Path | Roles | What it does |
|---|---|---|---|
| `POST` | `/api/v1/admin/auth/login` | Public (sign-in step) | Checks the password; returns a two-step challenge (or an enrolment token the first time). |
| `POST` | `/api/v1/admin/auth/mfa/enroll/start` | Public (sign-in step) | Starts two-step setup: returns the authenticator secret. |
| `POST` | `/api/v1/admin/auth/mfa/enroll/confirm` | Public (sign-in step) | Confirms two-step setup with a code; returns tokens and recovery codes. |
| `POST` | `/api/v1/admin/auth/mfa/verify` | Public (sign-in step) | Second sign-in step: authenticator or recovery code; returns tokens. |
| `POST` | `/api/v1/admin/auth/refresh` | Public (sign-in step) | Swaps a refresh token for new tokens. |
| `POST` | `/api/v1/admin/auth/logout` | Platform Admin | Ends this session. |
| `POST` | `/api/v1/admin/auth/logout-all` | Platform Admin | Ends all admin sessions. |
| `GET` | `/api/v1/admin/auth/sessions` | Platform Admin | Lists the admin's active sessions. |
| `POST` | `/api/v1/admin/auth/sessions/{session_id}/revoke` | Platform Admin | Ends one session. |
| `GET` | `/api/v1/admin/me` | Platform Admin | The signed-in Platform Admin. |

### Platform Admin: overview and showrooms

| Method | Path | Roles | What it does |
|---|---|---|---|
| `GET` | `/api/v1/admin/dashboard` | Platform Admin | Platform counts: showrooms by status, failed database setups, subscriptions by status and plan. |
| `GET` | `/api/v1/admin/activity` | Platform Admin | The platform audit log, newest first. |
| `GET` | `/api/v1/admin/showrooms` | Platform Admin | Lists showrooms (status, search, paging). |
| `POST` | `/api/v1/admin/showrooms` | Platform Admin | Creates a showroom, starts its database setup and invites the Owner. With `database_held_by: "CUSTOMER"` the database is the customer's own, and setup waits (`AWAITING_DETAILS`) until `sudo qq connect-database` is run on the server. |
| `GET` | `/api/v1/admin/showrooms/{tenant_id}/overview` | Platform Admin | A showroom's details, Owners, staff usage and entitlements. |
| `POST` | `/api/v1/admin/showrooms/{tenant_id}/owner-invitation` | Platform Admin | Sends a new Owner invitation (to a new address, or again to a pending one). |
| `POST` | `/api/v1/admin/showrooms/{tenant_id}/suspend` | Platform Admin | Locks a showroom at once, with a reason. |
| `POST` | `/api/v1/admin/showrooms/{tenant_id}/reactivate` | Platform Admin | Lifts a suspension. |
| `POST` | `/api/v1/admin/showrooms/{tenant_id}/database/retry` | Platform Admin | Retries a failed database setup, or a customer-held database that couldn't be used. Every showroom endpoint answers 503 `SHOWROOM_DATABASE_UNAVAILABLE` while a customer-held database can't be reached. |
| `POST` | `/api/v1/admin/showrooms/{tenant_id}/close` | Platform Admin | Closes a showroom that has left; its data is deleted after the waiting time. |
| `POST` | `/api/v1/admin/showrooms/{tenant_id}/reopen` | Platform Admin | Reopens a closed showroom before its data is deleted. |

### Platform Admin: plans and subscriptions

| Method | Path | Roles | What it does |
|---|---|---|---|
| `GET` | `/api/v1/admin/plans` | Platform Admin | Lists plans. |
| `POST` | `/api/v1/admin/plans` | Platform Admin | Adds a plan. |
| `PATCH` | `/api/v1/admin/plans/{code}` | Platform Admin | Edits a plan's name, price, description or availability. |
| `GET` | `/api/v1/admin/plans/{code}/entitlements` | Platform Admin | A plan's features and limits, with readable names. |
| `PUT` | `/api/v1/admin/plans/{code}/entitlements` | Platform Admin | Changes a plan's features and limits. |
| `GET` | `/api/v1/admin/subscriptions` | Platform Admin | Lists subscriptions, including open showrooms with no plan yet (status `NO_PLAN`). |
| `PUT` | `/api/v1/admin/showrooms/{tenant_id}/subscription` | Platform Admin | Puts a showroom on a plan. |
| `PUT` | `/api/v1/admin/showrooms/{tenant_id}/subscription/status` | Platform Admin | Sets a subscription's status by hand. |
| `POST` | `/api/v1/admin/showrooms/{tenant_id}/payments` | Platform Admin | Records a payment; extends the paid period. |
| `GET` | `/api/v1/admin/showrooms/{tenant_id}/payments` | Platform Admin | A showroom's payments. |
| `POST` | `/api/v1/admin/showrooms/{tenant_id}/subscription/cancel` | Platform Admin | The subscription ends when the paid period does (then read-only), with no overdue or grace stages. |
| `POST` | `/api/v1/admin/showrooms/{tenant_id}/subscription/resume` | Platform Admin | Undoes a cancellation at period end. |
| `GET` | `/api/v1/admin/plan-requests` | Platform Admin | Plan-change requests from Owners (pending by default). |
| `POST` | `/api/v1/admin/plan-requests/{request_id}/approve` | Platform Admin | Approves a plan change and applies it. |
| `POST` | `/api/v1/admin/plan-requests/{request_id}/reject` | Platform Admin | Rejects a plan change with a reason. |
| `GET` | `/api/v1/admin/credits` | Platform Admin | Messages and credits across all showrooms: used, left, month-end estimate, credits sold, and who will run short. |
| `PUT` | `/api/v1/admin/credits/price` | Platform Admin | Sets the price of one credit; `null` stops selling them. |
| `POST` | `/api/v1/admin/showrooms/{tenant_id}/credits` | Platform Admin | Adds credits to a showroom, with a reason. |
| `GET` | `/api/v1/admin/online-payments` | Platform Admin | Online payments by status (those needing a decision by default). |
| `POST` | `/api/v1/admin/online-payments/{order_id}/resolve` | Platform Admin | Notes what was done about a payment that couldn't be applied. Moves no money. |

### Platform Admin: legal identity

| Method | Path | Roles | What it does |
|---|---|---|---|
| `GET` | `/api/v1/admin/showrooms/{tenant_id}/legal-identity` | Platform Admin | A showroom's legal details. |
| `PUT` | `/api/v1/admin/showrooms/{tenant_id}/legal-identity` | Platform Admin | Sets a showroom's legal details. |
| `GET` | `/api/v1/admin/legal-identity-requests` | Platform Admin | Owners' change requests (pending by default). |
| `POST` | `/api/v1/admin/legal-identity-requests/{request_id}/approve` | Platform Admin | Approves a change request and applies it. |
| `POST` | `/api/v1/admin/legal-identity-requests/{request_id}/reject` | Platform Admin | Rejects a change request with a reason. |
