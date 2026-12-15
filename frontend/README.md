# QuickQuotation frontends

Two apps from one package: the **showroom app** (Owners, Heads of Sales, Salespersons) and the **Platform Admin
app**. They share components, styles and the light/dark themes, but have separate pages, ports, builds and sessions.

React 18 + TypeScript + Vite, written for QuickQuotation from its API (no code from other repositories).
React Router for pages, TanStack Query for server data, hand-written CSS with light and dark themes.

## Run locally

```
# backend (from the repository root)
python infra/dev_env.py    # adds any missing local secrets to backend/.env (never changes existing ones)
docker compose -p qq -f docker-compose.dev.yml --env-file backend/.env --profile dev up -d
./qq.sh python -m scripts.dev_bootstrap      # once: plans, Platform Admin, "Demo Motors" with three users

# frontend
cd frontend && npm install
npm run dev          # showroom app        http://localhost:5180  (proxies /api to the showroom API on 8100)
npm run dev:admin    # Platform Admin app  http://localhost:5181  (proxies /api to the admin API on 8101)
```

Demo sign-in details are written to `backend/.dev-credentials.json` (gitignored). Each dev server proxies `/api`, so
the browser talks to a single origin. In development, invitation emails are printed in the API containers' logs
(`docker compose -p qq logs admin-api`), and their links open the local showroom app's `/showroom/invite` page.

The Platform Admin's first sign-in sets up two-step verification (scan the QR code with an authenticator app) and
shows recovery codes once. To start over: `./qq.sh python -m scripts.platform_admin reset-mfa`.

## Rules this app follows

- The server decides everything: navigation only hides what a role can't use; every rule is enforced by the API.
- Money arrives as decimal strings and is formatted for display only, never calculated here.
- Times are shown in IST.
- Access tokens live in memory. The refresh token is in `sessionStorage` (this tab only) so a reload stays signed in;
  it rotates on every use and replaying an old one ends the session. **Follow-up:** move it to an HttpOnly,
  SameSite=Strict cookie once the API supports cookie refresh (SECURITY §2), removing it from script reach.

The admin app keeps its refresh token under its own key, and its tokens are only accepted by the admin API, so a
showroom session and an admin session in the same browser never mix.

## Checks

```
npm run typecheck
npm run build          # showroom app -> dist/
npm run build:admin    # Platform Admin app -> dist-admin/
```
