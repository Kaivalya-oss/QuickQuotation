# Architecture

QuickQuotation has two applications backed by one API service and a provisioning worker:

- **Showroom application**, used by each showroom's Owners, Heads of Sales and Salespersons.
- **Platform Admin application**, used by QuickQuotation's single platform administrator.

Requirements below are marked **Confirmed** (decided by the product owner) or **Proposed** (recommended,
awaiting a decision). Only confirmed requirements should be treated as fixed.

## 1. Components

```
 Showroom app (browser)         Platform Admin app (browser, separate domain)
          |                                   |
          | showroom session (JWT)            | admin session (separate signing key + MFA)
          v                                   v
 +---------------------+            +------------------------+
 | Showroom API        |            | Platform Admin API     |
 | (business + account |            | (separate process,     |
 |  routes)            |            |  least-privilege role) |
 +----------+----------+            +-----------+------------+
            |                                   |
            |   +--------------------------+    |
            +-->|  Control-plane database  |<---+
            |   |  (platform records only) |
            |   +-------------+------------+
            |                 ^
            |                 | provisioning state
            |   +-------------+------------+       +---------------------------+
            |   |  Provisioning worker     |------>| Showroom database cluster |
            |   |  (own process and role)  |       |  one database + roles     |
            |   +--------------------------+       |  per showroom             |
            |                                      +-------------+-------------+
            +------- runtime role, per showroom, TLS ------------>|
                                                                  
 Secrets manager: runtime credentials (API can read), schema-owner credentials (worker only)
 Object storage (proposed): issued quotation PDFs, per-showroom prefix
 Outbound: transactional email provider, WhatsApp Business provider (platform-owned accounts)
```

### Responsibilities

| Component | Responsibility | Must never |
|---|---|---|
| Showroom API | Authenticates showroom users, resolves the showroom from the session, serves business routes against that showroom's database only | Accept a showroom ID from the client as authority; read another showroom's database or secrets |
| Platform Admin API | Showrooms, plans, entitlements, subscriptions, legal identity verification, platform activity | Read showroom business data or any database credential |
| Provisioning worker | Creates each showroom's database and roles, runs schema migrations, verifies grants | Run inside API request handlers; hold the API's signing keys |
| Control-plane database | Platform records: showrooms, accounts, memberships, sessions, plans, subscriptions, audit | Hold customers, vehicles, quotations or any showroom business record |
| Showroom databases | All of one showroom's business data | Be reachable by any other showroom's role |

## 2. Platform infrastructure

| Requirement | Status | Notes |
|---|---|---|
| Exactly one global Platform Admin | **Confirmed** | Separate application, sign-in with MFA, no second admin, no showroom role |
| Showrooms are created only by the Platform Admin | **Confirmed** | No public self-registration |
| Owner joins by emailed, single-use, expiring invitation | **Confirmed** | Accepting the invitation proves the email address |
| QuickQuotation hosts each showroom's database | **Confirmed** | One isolated PostgreSQL database per showroom; Owners never supply or connect a database |
| Provisioning runs as a separate background worker with explicit, resumable states | **Confirmed** | Passwords never rotated on retry; rotation is a separate operation |
| A showroom opens only when its database is ready **and** an Owner has accepted | **Confirmed** | |
| Tenant isolation: showroom from the server-side session only | **Confirmed** | |
| Central database holds no showroom business data | **Confirmed** | |
| Subscription plans: Basic ₹1,500, Intermediate ₹1,850, Advanced ₹2,000 per month | **Confirmed** | Prices are plan data, not code |
| Centrally managed, default-deny plan entitlements | **Confirmed** | No plan-name checks in code; role and plan checked separately |
| Employee limits differ per plan | **Confirmed** | Base limit 5 (no plan or lapsed plan). Per-plan numbers: **Proposed** 5 / 10 / 20 |
| Staff limit counts Heads of Sales and Salespersons (active or invited); Owners never count | **Confirmed** | |
| Over the limit after a downgrade: nobody removed, new staff refused, Owner asked to deactivate | **Confirmed** | |
| Subscription lifecycle: pending, active, past due, grace, cancelled | **Confirmed** (states) | Grace period length: **open decision** |
| Cancellation becomes read-only after the grace period | **Confirmed** | Read-only never blocks sign-in, reads, exports, billing or reactivation |
| Suspension blocks every showroom user; deletes nothing | **Confirmed** | |
| Platform-level monitoring (provisioning state, failures, activity log) | **Confirmed** (admin views) | Alerting and metrics stack: **Proposed** (see INFRASTRUCTURE.md) |
| Data retention after cancellation | **Open decision** | |

## 3. Showroom application

### Roles

| Role | Confirmed scope |
|---|---|
| **Owner** | Everything in the showroom: employees, branding, integrations, financial analytics, customer deletion, subscription view (read-only). Several Owners per showroom are allowed. |
| **Head of Sales** | Showroom-wide operational data and individual quotation prices; **no financial aggregates** (revenue, totals, averages). May invite, deactivate and reactivate **Salespersons only**; never changes roles, Owners or billing. |
| **Salesperson** | Own quotations, own customers and permitted work; no team-wide analytics. |

Role permissions and plan entitlements are separate: a plan can make a feature available to the showroom,
but the role still decides who may use it.

### Features

| Feature | Status | Notes |
|---|---|---|
| Employee management (invite, deactivate, reactivate, role change) | **Confirmed** | Owner: all; Head of Sales: Salespersons only. Invitations sent by platform email. |
| Customer management | **Confirmed** | Salesperson sees customers they created or quoted; deletion Owner-only |
| Vehicle catalogue (manufacturer, model, variant, prices) | **Confirmed** | Owner and Head of Sales manage; duplicates refused; Salespersons read only |
| Inventory (units, reserve, release) | **Confirmed** | |
| Quotations with price breakdown | **Confirmed** | Ex-showroom, insurance, RTO, accessories, offer |
| Government and company discounts, each as an amount or a percentage | **Confirmed** | Backend limits; discount history kept |
| Two-vehicle comparison in one quotation | **Confirmed** | Each option priced independently |
| Cash / Finance payment mode | **Confirmed** | One mode per quotation |
| Quotation PDF with the showroom's branding and verified legal identity | **Confirmed** | Template presets; restricted design options per plan |
| Draft → issue → immutable stored revisions | **Proposed** | Required before "print the stored PDF" (decisions D-5, D-7, D-17, D-27 open) |
| Printing | **Confirmed** (print) / **Proposed** (print the stored PDF instead of an HTML layout) | |
| Email quotations | **Confirmed** | Sender identity per showroom: **Proposed** |
| WhatsApp quotations | **Confirmed** | Platform pays for WhatsApp; per-showroom usage ledger, allowances and caps (values: **open**) |
| Customer consent, opt-out, quiet hours, duplicate prevention for customer messages | **Confirmed** | |
| Leads (stages) and follow-ups | **Confirmed** | |
| Automatic reminders to employees **and customers** | **Confirmed** | Customer reminders need consent and the messaging ledger |
| In-app notifications | **Confirmed** | Each user sees only their own |
| Lead inactivity detection, unattended-lead report | **Confirmed** (plan feature) | Thresholds: **open decision** |
| Automatic lead escalation | **Confirmed** (plan feature) | Policy: **open decision** |
| Analytics: dashboards by role | **Confirmed** | |
| Performance comparison, conversion funnel, response time, follow-up effectiveness | **Confirmed** (plan features) | Definitions of "response" and "effective": **open decisions** |
| Reports and exports (day or range; Excel/CSV) | **Confirmed** | Money totals Owner-only |
| Test rides | **Confirmed** (exists in the frontend) | |
| Voice input for quotations | **Proposed** | Needs QuickQuotation's own speech-to-text provider |

## 4. Proposed plan matrix (awaiting final values)

| Feature | Basic | Intermediate | Advanced |
|---|:-:|:-:|:-:|
| Quotations, comparison, cash/finance, print, history, standard templates | ✓ | ✓ | ✓ |
| WhatsApp / email sharing (with monthly allowance) | ✓ | ✓ | ✓ |
| Advanced branding and layouts | | ✓ | ✓ |
| Custom template | | | ✓ |
| In-app follow-up reminders | ✓ | ✓ | ✓ |
| Configurable reminder intervals, inactivity detection, unattended-lead report, customer reminders | | ✓ | ✓ |
| Automatic escalation | | | ✓ |
| Salesperson activity reports | ✓ | ✓ | ✓ |
| Performance comparison, conversion, response-time, follow-up effectiveness | | | ✓ |
| Priority support | | | ✓ |
| Staff limit (proposed) | 5 | 10 | 20 |

## 5. Request flow

1. The client sends a bearer token. The API verifies it, loads the session and the user's **active
   membership** for the showroom named in the token, and the showroom's status. A client-supplied showroom
   ID is ignored for authorisation.
2. Role check, then plan-entitlement check where a route needs one.
3. The API opens a session on **that showroom's** database with its runtime credential (cached per
   showroom, never shared across showrooms).
4. Background jobs iterate showrooms one at a time, each in its own database session, and skip showrooms
   whose plan doesn't include the job's feature.
