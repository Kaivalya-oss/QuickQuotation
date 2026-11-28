# Migration Plan

How QuickQuotation goes from documentation to a working product **without** copying code, history,
credentials or data from earlier repositories.

"Migration" here means moving the *product* to an independent codebase. It does not mean moving
customer data: no customer data is migrated (see §5).

## Step 0 — Close ownership questions (blocking)

Before any component is reused, the owner of this repository obtains and records, in
[OWNERSHIP_PROVENANCE.md](OWNERSHIP_PROVENANCE.md):

1. Written permission from each contributor to any earlier code that is to be reused, or a decision to
   rebuild that part independently.
2. Confirmation of whether any institutional (college) policy applies to work created for the course
   project, and what it allows. This document makes no assumption either way.
3. The licence of the frontend starting template and of each third-party dependency to be used.

Until a row says **APPROVED FOR REUSE** with a reference to the written permission, treat it as
**NOT APPROVED FOR REUSE** and build it independently.

## Step 1 — Repository and tooling

- Create the empty private repository on GitHub and push this documentation commit.
- Choose the backend stack (open decision; nothing in the contract requires a particular framework).
- Set up CI: lint, type check, tests, dependency scan, secret scan.
- Add a `CONTRIBUTING.md` requiring every pull request to state the origin of its code (written fresh,
  third-party with licence, or an approved register row).

## Step 2 — Independent backend, in this order

Each item is written from the documents here (API contract, database design, security), not from earlier
source code. Each ends with tests, including tenant-isolation tests.

| # | Slice | Done when |
|---|---|---|
| 2.1 | Control plane: accounts, sessions, Platform Admin with MFA | Admin can sign in with MFA; one-admin constraint enforced |
| 2.2 | Showrooms, invitations, memberships, roles | Admin creates a showroom; Owner accepts; roles enforced |
| 2.3 | Provisioning worker and per-showroom databases | Showroom opens only when database READY and Owner accepted; isolation tests pass |
| 2.4 | Plans, entitlements, subscriptions, staff limit | Plan matrix configurable; limits enforced under concurrency |
| 2.5 | Catalogue, inventory, offers | Duplicates refused; reservation is atomic |
| 2.6 | Customers and quotations (pricing, discounts, comparison, cash/finance) | Totals server-computed; snapshots stored |
| 2.7 | Quotation PDF and branding (own template code) | PDF matches settings; legal identity printed |
| 2.8 | Leads, follow-ups, test rides, notifications, reminders | Reminders deduplicated; scoped per user |
| 2.9 | Email and WhatsApp with consent, ledger and caps | Opt-out respected; usage metered |
| 2.10 | Dashboards, reports, analytics (role- and plan-gated) | Financial aggregates Owner-only |

## Step 3 — Frontend

The existing frontends are listed in the provenance register and are not approved for reuse. Options, to be
decided with the contributors:

- **A.** Obtain written permission and reuse them, recording the permission; or
- **B.** Build new frontends against the same API contract.

Either way, remove dependencies QuickQuotation doesn't need (the template's Supabase client), move
speech-to-text behind the backend, and replace all product naming.

## Step 4 — Infrastructure

Create new accounts and resources listed in [INFRASTRUCTURE.md](INFRASTRUCTURE.md). Generate every secret
fresh. Staging first, with generated sample data only.

## Step 5 — Data

- **No customer data is migrated** from any earlier deployment, database or backup.
- Showrooms that join QuickQuotation start empty and enter their own data, or import it themselves through
  a documented import feature (proposed) under their own control.
- Vehicle catalogue starter data, if offered, is compiled fresh from public manufacturer information.

## Step 6 — Launch prerequisites

- All provenance rows for shipped components resolved.
- Privacy notice, terms of service, retention and deletion policy reviewed by a qualified adviser.
- Security checklist in [SECURITY.md](SECURITY.md) complete; external penetration test recommended.
- Backups and restore tested; monitoring and alerts live.

## Open decisions

| ID | Decision |
|---|---|
| OD-1 | Backend language and framework |
| OD-2 | Cloud provider and region |
| OD-3 | Per-plan staff limits (proposed 5 / 10 / 20) and messaging allowances and caps |
| OD-4 | Grace period length; data retention after cancellation |
| OD-5 | Reminder lead times, quiet hours, inactivity thresholds, escalation policy |
| OD-6 | Issued quotation revisions (immutability, numbering, re-issue rules) |
| OD-7 | Frontend: reuse with permission, or rebuild |
| OD-8 | Product name and domain availability (trademark search) |
