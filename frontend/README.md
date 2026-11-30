# QuickQuotation showroom app

React 18 + TypeScript + Vite, written for QuickQuotation from its API (no code from other repositories).
React Router for pages, TanStack Query for server data, hand-written CSS with light and dark themes.

## Run locally

```
# backend (from the repository root)
docker compose -p qq -f docker-compose.dev.yml --env-file backend/.env --profile dev up -d
./qq.sh python -m scripts.dev_bootstrap      # once: plans, Platform Admin, "Demo Motors" with three users

# frontend
cd frontend && npm install && npm run dev    # http://localhost:5180
```

Demo sign-in details are written to `backend/.dev-credentials.json` (gitignored). The dev server proxies `/api` to
the API on 127.0.0.1:8100, so the browser talks to a single origin.

## Rules this app follows

- The server decides everything: navigation only hides what a role can't use; every rule is enforced by the API.
- Money arrives as decimal strings and is formatted for display only, never calculated here.
- Times are shown in IST.
- Access tokens live in memory. The refresh token is in `sessionStorage` (this tab only) so a reload stays signed in;
  it rotates on every use and replaying an old one ends the session. **Follow-up:** move it to an HttpOnly,
  SameSite=Strict cookie once the API supports cookie refresh (SECURITY §2), removing it from script reach.

## Checks

```
npm run typecheck
npm run build
```
