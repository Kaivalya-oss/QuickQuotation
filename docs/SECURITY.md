# Security

Requirements every QuickQuotation component must meet. "Must" items block release.

## 1. Tenant isolation

- The showroom is resolved **only** from the server-side session. Showroom IDs in paths, queries, bodies
  or headers are never authority; the session's membership must be `ACTIVE` and the showroom not suspended.
- Each showroom has its own database and its own runtime role; a showroom's role cannot connect to any
  other showroom's database (`CONNECT` revoked from `PUBLIC`).
- Connection credentials come from the secrets manager by showroom ID resolved from the session. Engines
  and pools are cached per showroom and never reused for another.
- Background jobs process one showroom per database session and never join data across showrooms.
- **Must:** an automated test suite proves that a user of showroom A cannot read, change or list any record of
  showroom B through any route, including by guessing IDs.

## 2. Authentication

| Area | Requirement |
|---|---|
| Passwords | Argon2id; minimum 12 characters; checked against a breached-password list; never logged |
| Showroom tokens | Short-lived access token (≈15 min) bound to a revocable session row; separate signing key from admin |
| Admin tokens | Separate audience and key; MFA (TOTP) required; refresh tokens rotated on use and stored hashed |
| Recovery codes | Generated once, shown once, stored hashed, single use |
| Lockout | Progressive delay and temporary lock after repeated failures, per account and per IP |
| Invitations | Random 256-bit tokens, stored hashed, single use, expire (proposed 72 h), sent only by email in production |
| Sign-out | Single session and all sessions; password change and deactivation revoke every session |

Exactly one Platform Admin exists. There is no route to create a second one; admin bootstrap is a one-time,
offline operator procedure documented outside this repository.

## 3. Authorisation

- Role check first, then plan entitlement. A plan never widens a role.
- Head of Sales may invite, deactivate and reactivate Salespersons only; never Owners, never role changes, never billing.
- Financial aggregates (revenue, totals, averages) go to Owners only. Heads of Sales see individual
  quotation prices but not aggregates.
- Salespersons see only records they own.
- The last active Owner cannot be removed or demoted.
- Every refusal returns a code (`FORBIDDEN`, `PLAN_FEATURE_NOT_INCLUDED`, `PLAN_STAFF_LIMIT`, …) without
  revealing whether a record in another scope exists (return `404` for out-of-scope IDs).

## 4. Secrets and credentials

- No credential, key or token is ever committed. `.env.example` lists names with empty values.
- **No credential from any earlier project or deployment is reused.** Every key, password, signing secret,
  provider account and certificate for QuickQuotation is newly generated.
- Production secrets live in a managed secrets store. The API can read runtime database credentials only;
  schema-owner credentials are readable only by the provisioning worker.
- The control-plane database stores secret **references**, never secret values.
- Logs, error responses and audit entries never contain passwords, tokens, connection strings or full
  customer phone numbers.
- Secret rotation is a separate, audited operation, never a side effect of retrying provisioning.

## 5. Data protection

- TLS for all client traffic (HSTS) and for every database connection (`sslmode=verify-full`).
- Encryption at rest for databases, backups and object storage.
- Uploaded files: type sniffed (not trusted from the client), size-limited, stored under a per-showroom
  prefix, served with `Content-Disposition` and `X-Content-Type-Options: nosniff`.
- Customer messaging requires recorded consent; opt-outs are honoured immediately; quiet hours respected.
- Personal data is handled under India's Digital Personal Data Protection Act, 2023. A privacy notice,
  retention schedule and data-deletion procedure are required before real customer data is stored
  (open decisions; legal review needed).

## 6. Application hardening

- Input validated on the server for every field; totals and discounts always computed server-side.
- Parameterised queries only.
- CORS restricted to the two frontend origins; the admin app on its own origin.
- Security headers: CSP, `frame-ancestors 'none'`, `Referrer-Policy`, `Permissions-Policy`.
- Rate limits on sign-in, invitation, MFA, messaging and export routes.
- Dependency scanning and lockfiles; no unpinned production dependencies.
- PDF generation runs with no network access and bounded time and memory.

## 7. Audit

- Platform audit log (append-only) for: sign-ins and failures, admin actions, showroom creation,
  suspension, plan and subscription changes, entitlement edits, legal identity decisions, provisioning.
- Showroom activity log for: member changes, customer deletion, catalogue price changes, quotation status
  and discount changes, messages sent.
- The application role cannot update or delete audit rows. Retention: proposed 1 year (open decision).

## 8. Reporting a vulnerability

Report privately to the repository owner. Do not open a public issue for security problems.
