# Ownership and Provenance Register

This register records **where each component of earlier work came from and whether QuickQuotation may
reuse it**. It records facts from Git history only. It does **not** decide or claim legal ownership of
any component, and it makes no assumption about any college or institutional intellectual-property rule.
Those questions are open and must be answered by the people and institution concerned.

## Reuse status values

| Status | Meaning |
|---|---|
| **NOT APPROVED FOR REUSE** | Must not be copied, adapted or used as a source. Build independently from QuickQuotation's own documents. |
| **APPROVED FOR REUSE** | Written permission from every contributor (and any other party with a claim) is recorded in this register with a reference. No row has this status today. |
| **INDEPENDENT** | Written fresh for QuickQuotation in this repository. |

Default: anything not listed is **NOT APPROVED FOR REUSE**.

## Source repositories (facts from Git history, read 2026-11-28)

| Repository | Branch / HEAD read | Licence file | Contributors (commit author names) |
|---|---|---|---|
| `Kaivalya-oss/Kaivalya-oss-voicequote-backend` | `feat/product-changes` @ `add4e0e` | None found | MeethSangani — 9 commits, all 2026-09-30 (`10708c4` … `d0daa3a`); Kaivalya-oss — 53 commits, 2026-10-02 (`c8c44a5`) to 2026-11-28 (`add4e0e`), of which 50 carry a `Co-Authored-By: Claude` trailer |
| `Kaivalya-oss/Quotation_voice_project` (frontend) | `feat/product-changes` @ `b43bed2` | None found | Lovable — 2 commits, including the template commit `930839b` (2026-07-31, "template: tanstack_start_ts_current"); gpt-engineer-app[bot] — 18 commits from 2026-07-31; Kaivalya-oss — 30 commits from `d1a790b` (2026-09-04) to `b43bed2` |

No Git history, code or configuration from these repositories has been transferred into this repository.

## Register

### Backend (`Kaivalya-oss-voicequote-backend`)

| Component | Origin commit(s) | Contributors | Reuse permission | Status | Independent implementation required |
|---|---|---|---|---|---|
| Database models and initial migrations | `10708c4`, later changes by Kaivalya-oss | MeethSangani; Kaivalya-oss | None recorded | **NOT APPROVED FOR REUSE** | Yes — see DATABASE_DESIGN.md |
| Authentication, RBAC, customer management | `88c4346`, later changes | MeethSangani; Kaivalya-oss | None recorded | **NOT APPROVED FOR REUSE** | Yes |
| Vehicle catalogue, inventory locking, offers | `d9325cb`, later changes | MeethSangani; Kaivalya-oss | None recorded | **NOT APPROVED FOR REUSE** | Yes |
| Quotation engine, EMI calculator, PDF generator | `5cd5d6f`, later changes | MeethSangani; Kaivalya-oss | None recorded | **NOT APPROVED FOR REUSE** | Yes |
| WhatsApp integration, lead state machine, follow-ups, test rides | `058cb7f`, later changes | MeethSangani; Kaivalya-oss | None recorded | **NOT APPROVED FOR REUSE** | Yes |
| Dashboard analytics, reporting, AI service | `7388034`, later changes | MeethSangani; Kaivalya-oss | None recorded | **NOT APPROVED FOR REUSE** | Yes |
| Seed data script | `24ace13` | MeethSangani | None recorded | **NOT APPROVED FOR REUSE** | Yes — compile fresh data |
| Test suite | `b8448bc`, later tests | MeethSangani; Kaivalya-oss | None recorded | **NOT APPROVED FOR REUSE** | Yes |
| Dockerfile, compose, original API contract document, README | `d0daa3a`, later changes | MeethSangani; Kaivalya-oss | None recorded | **NOT APPROVED FOR REUSE** | Yes |
| Multi-tenant control plane (showrooms, memberships, sessions, Platform Admin, MFA) | Kaivalya-oss commits from `c8c44a5`, built on files above | Kaivalya-oss (AI-assisted per trailers), on a base by MeethSangani | None recorded | **NOT APPROVED FOR REUSE** (disputed: mixed authorship) | Yes |
| Hosted provisioning worker and per-showroom databases | Kaivalya-oss commits, latest `add4e0e` | Kaivalya-oss (AI-assisted) | None recorded | **NOT APPROVED FOR REUSE** (disputed: mixed history) | Yes |
| Plans, entitlements, subscriptions, staff limit | Kaivalya-oss commits to `add4e0e` | Kaivalya-oss (AI-assisted) | None recorded | **NOT APPROVED FOR REUSE** (disputed: mixed history) | Yes |
| Notifications, PDF settings, legal identity | Kaivalya-oss commits | Kaivalya-oss (AI-assisted), on a base by MeethSangani | None recorded | **NOT APPROVED FOR REUSE** (disputed: mixed history) | Yes |
| Backend configuration, credentials, deployed databases and their data | — | — | Not applicable | **NOT APPROVED FOR REUSE** | Yes — new accounts, fresh secrets, no data |

### Frontend (`Quotation_voice_project`)

| Component | Origin commit(s) | Contributors | Reuse permission | Status | Independent implementation required |
|---|---|---|---|---|---|
| Project template (TanStack Start scaffold) | `930839b` | Lovable | Template terms not reviewed | **NOT APPROVED FOR REUSE** | Yes, or reuse after licence review |
| Generated app screens and components | 18 bot commits from 2026-07-31 | gpt-engineer-app[bot] (Lovable), prompted by the account holder | Platform terms not reviewed | **NOT APPROVED FOR REUSE** | Yes, or reuse after terms review and contributor agreement |
| Showroom app pages (quotations, customers, leads, settings, team, plan) | Kaivalya-oss commits `d1a790b` … `b43bed2` | Kaivalya-oss (AI-assisted), on generated code | None recorded | **NOT APPROVED FOR REUSE** (disputed: mixed history) | Yes, or reuse after Step 0 |
| Platform Admin app (`admin/`) | Kaivalya-oss commits | Kaivalya-oss (AI-assisted) | None recorded | **NOT APPROVED FOR REUSE** | Yes, or reuse after Step 0 |
| Supabase client and voice transcription function | Template / bot commits | Lovable; gpt-engineer-app[bot] | Not reviewed | **NOT APPROVED FOR REUSE** | Yes — backend-side provider, QuickQuotation's own account |

### This repository

| Component | Origin | Status |
|---|---|---|
| All documents in `docs/`, `README.md`, `.gitignore`, `.env.example` | Written fresh in this repository's first commit | **INDEPENDENT** |
| API contract (interface description) | Written from observing the frontend's requests and types; no backend code copied | **INDEPENDENT** text describing an interface. Whether the interface itself raises any reuse question is an open item (see O-4) |

## Outstanding ownership dependencies

| ID | Item | Who can resolve it |
|---|---|---|
| O-1 | Permission (or not) from MeethSangani for any backend work they authored, and for later work built on it | MeethSangani and the repository owner |
| O-2 | Whether any college or course rule applies to work created for the mini project, and what it permits | The institution; not assumed here |
| O-3 | Terms of the Lovable template and generated code | Repository owner, reviewing Lovable's terms |
| O-4 | Whether documenting the existing frontend's interface needs any permission | Repository owner, with advice if needed |
| O-5 | Treatment of AI-assisted contributions (Claude trailers, generated code) under the applicable terms and rules | Repository owner, with advice if needed |
| O-6 | Third-party dependency licences for whatever stack is chosen | Checked when dependencies are added |

## How to change a row

1. Obtain the permission in writing (email or signed note) from every listed contributor and any party
   identified under O-2 to O-5.
2. Add a row note with: date, who granted it, scope (which files or components, which commit), and where
   the written record is kept (not the record itself if it contains personal details).
3. Change the status only in a pull request reviewed by the repository owner.
