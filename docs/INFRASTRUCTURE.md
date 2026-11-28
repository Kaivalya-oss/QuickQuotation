# Infrastructure (proposed)

Nothing in this document has been provisioned. Every account listed is a **new QuickQuotation account**;
no hosting, database, email, WhatsApp, storage or AI-provider account from an earlier project is reused.

## 1. Environments

| Environment | Purpose | Data |
|---|---|---|
| Local | Development on a laptop with containers | Generated sample data only |
| Staging | Release testing | Generated sample data only; never a copy of production |
| Production | Live showrooms | Real data; created only after the provenance and legal items in MIGRATION_PLAN.md are closed |

## 2. Runtime components

| Component | Proposed form | Notes |
|---|---|---|
| Showroom API | Container (2+ instances behind a load balancer) | Stateless |
| Platform Admin API | Container, separate service and hostname | IP allow-list optional |
| Provisioning worker | Container, single active instance (advisory locks make extra instances safe) | Only component with database-admin rights |
| Scheduler / job worker | Container | Reminders, expiry, inactivity checks; iterates showrooms one at a time |
| Showroom frontend, Admin frontend | Static hosting + CDN | Separate origins |
| Control-plane database | Managed PostgreSQL with point-in-time recovery | |
| Showroom database cluster(s) | Managed PostgreSQL; one database per showroom | Add clusters as showroom count grows; `cluster_ref` per showroom |
| Secrets | Managed secrets store | Per-showroom entries |
| Object storage | S3-compatible bucket, per-showroom prefixes | Logos, issued PDFs |
| Email | Transactional email provider on a QuickQuotation domain (SPF, DKIM, DMARC) | Invitations, quotations |
| WhatsApp | WhatsApp Business Platform account owned by QuickQuotation | Platform pays; metered per showroom |
| Speech-to-text (proposed) | Provider account owned by QuickQuotation, called from the backend | Optional feature |

Cloud provider and region: **open decision**. An India region is recommended for latency and data-residency
expectations.

## 3. Networking

- Public: the two frontends and the two APIs over HTTPS only.
- Private: databases, secrets store and workers on a private network; no public database endpoints.
- Admin API optionally restricted by IP allow-list or VPN.

## 4. Configuration

All configuration via environment variables named in [`.env.example`](../.env.example). Values come from
the secrets store at deploy time. Separate values per environment; staging and production never share a
key, database or provider account.

## 5. Backups and recovery

- Control plane: continuous backup with point-in-time recovery; daily restore test (automated) in staging.
- Showroom databases: daily logical backup per showroom plus cluster-level PITR, so one showroom can be
  restored without affecting others.
- Proposed targets: RPO 15 minutes, RTO 4 hours (open decision).

## 6. Monitoring

| Signal | Proposed |
|---|---|
| Metrics | Request rate, latency, error rate per route; database connections per showroom; job durations |
| Logs | Structured JSON, request ID, showroom ID, no secrets or customer contact data |
| Alerts | API 5xx rate, provisioning `FAILED`, job backlog, backup failure, certificate expiry, messaging spend near cap |
| Admin views | Provisioning state, failed attempts, activity log (already in the API contract) |
| Uptime | External checks on both APIs and frontends |

## 7. CI/CD

- Every change: lint, type check, unit tests, tenant-isolation tests, dependency scan.
- Container images built once, labelled with the source commit, promoted staging → production.
- Migrations run by the provisioning worker as a release step, never by API instances at start-up.
- Production deploys require a manual approval.

## 8. Cost notes

WhatsApp messages are billed to QuickQuotation; per-plan allowances and spend caps (values open) protect the
platform. Database count grows with showrooms; plan pricing (₹1,500 / ₹1,850 / ₹2,000 per month) should be
checked against per-showroom hosting and messaging cost once a provider is chosen.
