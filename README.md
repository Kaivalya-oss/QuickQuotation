# QuickQuotation

QuickQuotation is a planned multi-tenant SaaS product for two-wheeler showrooms: staff create, print and
send vehicle quotations, manage customers, leads and follow-ups, and showroom owners see their team's
performance. A single platform administrator onboards showrooms and manages their subscriptions.

## Status

**Documentation only.** This repository contains no application code yet. It records the architecture,
API contract, database design, security model, infrastructure plan and the provenance rules that any
code added later must follow.

Nothing here is copied from earlier projects' source code. Where QuickQuotation's design relates to earlier
work, the relationship is recorded in [docs/OWNERSHIP_PROVENANCE.md](docs/OWNERSHIP_PROVENANCE.md), and
no component marked **NOT APPROVED FOR REUSE** may be brought in from elsewhere.

## Documents

| Document | Contents |
|---|---|
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | System components, roles, confirmed requirements and proposed features |
| [docs/API_CONTRACT.md](docs/API_CONTRACT.md) | The HTTP API the existing frontend expects, so an independent backend stays compatible |
| [docs/DATABASE_DESIGN.md](docs/DATABASE_DESIGN.md) | Proposed schema: platform records, per-showroom records, tenant isolation and data ownership |
| [docs/SECURITY.md](docs/SECURITY.md) | Authentication, authorisation, isolation, secrets and audit requirements |
| [docs/INFRASTRUCTURE.md](docs/INFRASTRUCTURE.md) | Hosting, databases, secrets, email, WhatsApp and storage, all on QuickQuotation's own accounts |
| [docs/MIGRATION_PLAN.md](docs/MIGRATION_PLAN.md) | How to get from documentation to a working, independently built product |
| [docs/OWNERSHIP_PROVENANCE.md](docs/OWNERSHIP_PROVENANCE.md) | Provenance register: where each component may come from and its reuse status |

## Ground rules

1. **No code from other repositories** until its row in the provenance register says it is approved for
   reuse, with the written permission recorded there.
2. **No credentials, customer data or production configuration** in this repository. `.env.example` holds
   variable names with empty values only.
3. **Independent infrastructure.** QuickQuotation uses its own databases, secrets, email, WhatsApp and
   hosting accounts; nothing is shared with earlier deployments.
4. **Ownership questions are open.** This repository makes no claim about the legal ownership of any
   earlier work; see the provenance register for what is unresolved.
