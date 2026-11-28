# Database Design (proposed)

An independent schema for QuickQuotation. It is a design, not a migration: no table here has been created
anywhere. It deliberately does not reproduce any earlier project's migration files.

PostgreSQL 16 or later. All primary keys are UUIDs. All tables have `created_at` and `updated_at`
(`timestamptz`, UTC). Money is `numeric(12,2)` in rupees.

## 1. Two kinds of database

| Database | Count | Holds | Never holds |
|---|---|---|---|
| **Control plane** (`qq_control`) | one | Platform records: accounts, showrooms, memberships, sessions, plans, entitlements, subscriptions, provisioning state, platform audit | Customers, vehicles, quotations, leads or any other showroom business record; any database password |
| **Showroom database** (`qq_sr_<short id>`) | one per showroom | All of that showroom's business data | Data of any other showroom; platform accounts' passwords |

Rationale: a mistake in one showroom's query cannot reach another showroom's rows, backups and deletion can
be done per showroom, and an Owner's data can be exported or removed as one unit.

### Tenant isolation rules

1. Each showroom database has two roles: a **schema owner** (used only by the provisioning worker for
   migrations) and a **runtime** role (used by the API: `SELECT/INSERT/UPDATE/DELETE` on application
   tables, no DDL, no `CREATE` on schema `public`, `CONNECT` on its own database only).
2. `CONNECT` on every showroom database is revoked from `PUBLIC`.
3. The API maps a session's showroom ID to that showroom's runtime credential from the secrets manager.
   It never builds a connection from a client-supplied value.
4. Rows inside a showroom database carry no `tenant_id`: the database *is* the tenant boundary.
5. Every control-plane table that relates to a showroom carries `tenant_id` and every query on it filters by
   the session's showroom.

## 2. Control plane

### 2.1 Accounts and sessions

**`user_accounts`** — a person who can sign in to the showroom app.

| Column | Type | Notes |
|---|---|---|
| id | uuid PK | |
| email | citext UNIQUE NOT NULL | verified by invitation acceptance |
| full_name | text | |
| password_hash | text | Argon2id |
| status | text | `ACTIVE`, `LOCKED`, `DISABLED` |
| failed_logins, locked_until | int, timestamptz | |
| last_login_at | timestamptz | |

**`user_sessions`** — `id, user_id FK, tenant_id FK NULL (the selected showroom), token_hash UNIQUE,
created_at, last_used_at, expires_at, revoked_at, ip, user_agent`. Access tokens carry the session ID;
revoking the row ends the session.

**`platform_admin`** — exactly one row, enforced by a unique index on a constant expression
(`CREATE UNIQUE INDEX one_admin ON platform_admin ((true))`).
`id, email, password_hash, mfa_secret_encrypted, mfa_enabled, recovery_code_hashes text[], status`.

**`admin_sessions`** — as `user_sessions`, with `refresh_token_hash` and `mfa_verified_at`.

### 2.2 Showrooms and membership

**`tenants`** (showrooms)

| Column | Type | Notes |
|---|---|---|
| id | uuid PK | |
| name | text NOT NULL | |
| slug | text UNIQUE | |
| status | text | `PROVISIONING`, `AWAITING_OWNER`, `ACTIVE`, `SUSPENDED`, `CLOSED` |
| suspended_reason | text NULL | |
| activated_at | timestamptz NULL | set when database ready **and** an Owner has accepted |

**`tenant_memberships`**

| Column | Type | Notes |
|---|---|---|
| id | uuid PK | |
| tenant_id | uuid FK → tenants | |
| user_id | uuid FK → user_accounts NULL | NULL until the invitation is accepted |
| email | citext NOT NULL | invited address |
| role | text | `OWNER`, `HEAD_OF_SALES`, `SALESPERSON` |
| status | text | `INVITED`, `ACTIVE`, `DEACTIVATED` |
| invitation_token_hash | text UNIQUE NULL | single use; cleared on acceptance |
| invitation_expires_at | timestamptz NULL | |
| invited_by | uuid NULL | |
| deactivated_at, deactivated_by | | |

Constraints: `UNIQUE (tenant_id, email)`; at least one active Owner per active showroom (checked in a
transaction holding the tenant row lock).

**Staff count** for `team.max_staff`: memberships with role `HEAD_OF_SALES` or `SALESPERSON` that are
`ACTIVE`, or `INVITED` with `invitation_expires_at > now()`. Owners never count. Invitations, reactivations
and role changes lock the `tenants` row (`SELECT … FOR UPDATE`) before counting, so concurrent requests
cannot exceed the limit.

**`tenant_legal_identity`** — `tenant_id PK, legal_name, gstin, address jsonb, verified_at, verified_by`.
**`legal_identity_change_requests`** — `id, tenant_id, proposed jsonb, reason, status, requested_by,
decided_by, decided_reason, decided_at`.

### 2.3 Hosted databases and provisioning

**`tenant_databases`** — one row per showroom.

| Column | Notes |
|---|---|
| tenant_id PK | |
| cluster_ref | which database cluster (a name, not a connection string) |
| database_name, owner_role_name, runtime_role_name | generated, never user-supplied |
| runtime_secret_ref, owner_secret_ref | **references** into the secrets manager; never the password |
| state | `REQUESTED` → `SECRETS_STORED` → `ROLES_CREATED` → `DATABASE_CREATED` → `PRIVILEGES_SET` → `MIGRATED` → `READY`; or `FAILED` |
| schema_version | migration head applied |
| last_error_code | a code only; no messages that could contain credentials |

**`provisioning_attempts`** — `id, tenant_id, from_state, to_state, started_at, finished_at, outcome,
error_code`. The worker takes a per-showroom advisory lock, resumes from the recorded state and never
regenerates a stored password on retry.

### 2.4 Plans, entitlements and subscriptions

**`plans`** — `id, code UNIQUE, name, price numeric(12,2), currency 'INR', description, is_active`.

**`entitlement_catalogue`** — `key PK, kind ('CORE' | 'RESTRICTED' | 'LIMIT'), label, base_value`.
Seeded from the catalogue in §2.5; unknown keys are refused when saving a plan.

**`plan_entitlements`** — `plan_id FK, key FK → entitlement_catalogue, value jsonb, PRIMARY KEY (plan_id, key)`.

**`tenant_entitlement_overrides`** (proposed) — per-showroom exceptions with `reason` and `expires_at`.

**`subscriptions`** — `id, tenant_id UNIQUE, plan_id, status ('PENDING' | 'ACTIVE' | 'PAST_DUE' | 'GRACE' |
'CANCELLED'), current_period_start, current_period_end, grace_until, cancelled_at`.
**`subscription_events`** — append-only history of plan and status changes with `actor` and `reason`.

Resolution: a showroom's effective value for a key = override (if live) → plan value (if the subscription
is in good standing) → `base_value`. Restricted features default to denied. A lapsed or missing plan
gets base values (for example `team.max_staff = 5`, messaging allowances `0`).

### 2.5 Entitlement catalogue

| Key | Kind | Base |
|---|---|---|
| quotations.core, quotations.comparison, quotations.print, quotations.history | CORE | on |
| pdf.standard_templates | CORE | on |
| pdf.advanced_branding, pdf.custom_template | RESTRICTED | off |
| comm.whatsapp, comm.email | RESTRICTED | off |
| comm.whatsapp_monthly_messages, comm.whatsapp_monthly_spend_cap_paise, comm.email_monthly_messages | LIMIT | 0 |
| reminders.in_app | CORE | on |
| reminders.configurable, reminders.customer | RESTRICTED | off |
| leads.inactivity_detection, leads.auto_escalation | RESTRICTED | off |
| reports.salesperson_activity | CORE | on |
| reports.unattended_leads | RESTRICTED | off |
| analytics.performance_comparison, analytics.conversion_funnel, analytics.response_time, analytics.followup_effectiveness | RESTRICTED | off |
| support.priority | RESTRICTED | off |
| team.max_staff | LIMIT | 5 |

### 2.6 Platform audit and messaging ledger

**`platform_audit_log`** — append-only: `id, actor_type ('ADMIN' | 'USER' | 'SYSTEM'), actor_id, tenant_id NULL,
action, target_type, target_id, summary, metadata jsonb (no secrets, no customer data), ip, at`.
The application role may `INSERT` and `SELECT` only.

**`messaging_usage`** — `tenant_id, channel, period (yyyy-mm), messages, cost_paise, PRIMARY KEY (tenant_id, channel, period)`.
Platform-paid WhatsApp is metered here against the plan's allowance and spend cap. Message bodies and
phone numbers stay in the showroom database.

## 3. Showroom database

### 3.1 People in the showroom

**`staff_profiles`** — a local mirror of active members for joins and display:
`membership_id PK (from control plane), user_id, display_name, role, is_active`. Updated by the API when
membership changes; authorisation still uses the control-plane membership.

### 3.2 Customers

**`customers`** — `id, name, phone (E.164), email, address, city, notes, created_by (membership_id),
whatsapp_consent bool, consent_at, consent_source, opted_out_at, deleted_at`.
Index on `phone`; uniqueness of phone is advisory (warn on duplicate), not enforced.

### 3.3 Catalogue and inventory

**`brands`** — `id, name`, unique on `lower(name)`.
**`vehicle_models`** — `id, brand_id FK, name, category`, unique on `(brand_id, lower(name))`.
**`variants`** — `id, model_id FK, name, fuel_type, colour, ex_showroom_price, insurance_price, rto_price,
other_charges, is_active, deleted_at`, unique on `(model_id, lower(name))` where not deleted.
**`accessories`** — `id, name, price, is_active`; **`variant_accessories`** — `(variant_id, accessory_id)`.
**`offers`** — `id, title, type ('AMOUNT' | 'PERCENTAGE'), value, valid_from, valid_to, is_active`;
**`offer_variants`** — `(offer_id, variant_id)`.
**`inventory_units`** — `id, variant_id, chassis_number UNIQUE, engine_number, colour,
status ('AVAILABLE' | 'RESERVED' | 'SOLD'), reserved_for_quotation_id, reserved_at, reserved_by`.
Reservation uses `UPDATE … WHERE status = 'AVAILABLE'` and checks the row count.

### 3.4 Quotations

**`quotations`**

| Column | Notes |
|---|---|
| id, number | number unique, per-showroom sequence (`QQ-2026-000123`) |
| customer_id FK, created_by | |
| status | `DRAFT`, `GENERATED`, `SENT`, `ACCEPTED`, `REJECTED`, `EXPIRED`, `CANCELLED` |
| payment_mode | `CASH`, `FINANCE` |
| notes, valid_until | |

**`quotation_options`** — one row per priced vehicle (`position` 1 = primary, 2 = comparison):
`quotation_id, position, variant_id`, a **snapshot** of every price used (`ex_showroom_price,
insurance_price, rto_price, accessories_total, offer_id, offer_discount, government_discount_type,
government_discount_value, government_discount_amount, company_discount_type, company_discount_value,
company_discount_amount, on_road_price, final_price`), `UNIQUE (quotation_id, position)`,
`CHECK (position IN (1,2))`. Snapshots mean later catalogue price changes never alter an issued quotation.

**`quotation_option_items`** — accessories and custom items: `option_id, kind ('ACCESSORY' | 'CUSTOM'),
accessory_id NULL, label, amount`.

**`quotation_status_history`**, **`quotation_discount_history`** — append-only change records with
`changed_by`, `reason`, `at`.

**`quotation_revisions`** (proposed) — immutable issued versions: `quotation_id, revision_no, content_hash,
pdf_object_key, issued_by, issued_at`. Required before "print the stored PDF".

### 3.5 Leads and follow-ups

**`leads`** — `id, customer_id, assigned_to, source, interested_variant_id, status ('NEW' … 'LOST'),
lost_reason, last_activity_at`.
**`lead_status_history`** — append-only.
**`follow_ups`** — `id, lead_id, assigned_to, scheduled_at, type, status ('SCHEDULED' | 'COMPLETED' |
'CANCELLED' | 'MISSED'), outcome, notes, completed_at`. Index on `(assigned_to, scheduled_at)` where scheduled.
**`test_rides`** — `id, lead_id, customer_id, variant_id, scheduled_at, status ('REQUESTED' | 'CONFIRMED' |
'COMPLETED' | 'CANCELLED'), notes`.

### 3.6 Notifications, messaging and settings

**`notifications`** — `id, recipient (membership_id), type, title, body, link, dedupe_key, read_at`.
`UNIQUE (recipient, dedupe_key)` prevents duplicate reminders.
**`outbound_messages`** — `id, channel ('WHATSAPP' | 'EMAIL'), quotation_id NULL, customer_id NULL, to_address,
template, status ('QUEUED' | 'SENT' | 'DELIVERED' | 'FAILED' | 'SKIPPED'), skip_reason, provider_message_id,
dedupe_key UNIQUE, sent_by, sent_at`.
**`showroom_settings`** — single row: PDF preset and branding, quiet hours, reminder lead times (values are
open decisions).
**`uploaded_files`** — `id, kind ('LOGO'), content_type, size_bytes, sha256, object_key`.
**`activity_log`** — showroom-level audit: `actor (membership_id), action, entity_type, entity_id, summary, at`.

## 4. Data ownership

| Data | Stored in | Belongs to | Notes |
|---|---|---|---|
| Customers, quotations, leads, follow-ups, test rides, inventory, catalogue, branding, messages | Showroom database | The showroom | QuickQuotation processes it on the showroom's behalf; exportable per showroom |
| Accounts, memberships, sessions | Control plane | Platform (about the person) | Needed to sign in; a person may belong to several showrooms |
| Plans, subscriptions, entitlements, usage ledger, platform audit | Control plane | Platform | |
| Legal identity | Control plane | Showroom (verified by platform) | Printed on quotations |
| Database credentials | Secrets manager | Platform | Never in either database |

Retention after cancellation, data export format and deletion timelines are **open decisions** and must
be settled (and reflected in terms of service) before real customer data is stored.

## 5. Migrations

- Two independent migration chains: control plane, and the showroom schema (applied to every showroom
  database by the provisioning worker, one database at a time, recording `schema_version`).
- Every migration has a tested downgrade or is explicitly marked irreversible with a reason.
- No migration reads or writes business data across showrooms.
