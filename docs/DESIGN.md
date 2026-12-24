# Design principles — Tradio

Concise rules only. The detailed target architecture, route keep/cut list and failure → fix table live in
[`../DESIGN.md`](../DESIGN.md); history in [`../FEATURES.md`](../FEATURES.md) and [`../HEALTH.md`](../HEALTH.md).

## Visual language
- **Dark trading-terminal look.** Tokens in `frontend/app/globals.css`: `--bg #16161E`, `--surface #1E1E28`,
  `--border #2A2A3A`, `--accent #00E5FF` (brand/primary), `--up #00C087` (gain, Buy), `--down #FF4D4D` (loss, Sell,
  errors), `--text #E8EDF7`, `--muted #8890A8`. Use the variables, not new hex values.
- **Type:** Geist Sans for UI, Geist Mono for the wordmark and dense status rows; `tabular-nums` everywhere so
  figures line up.
- **Components:** a handful of global classes (`.card`, `.input`, `.btn`, `.up/.down/.muted`, plain `table`) plus
  Tailwind v4 utilities. No component library, no animation library, no theming (light mode was cut). Dark-only is permanent (Owner, 24 Dec 2026).
- **Money:** always `inr()` from `lib/api.ts` (en-IN grouping, ₹); `—` for unknown, never `₹0`.
- Spacing is Tailwind's default scale; 4 px radius; content max width `max-w-5xl`.

## Interaction principles
- **Feedback on every action:** order result line ("Bought 3 @ ₹2,500.00") or the backend's error text in `--down`.
  The UI shows an *estimate*; the server's fill price is the truth.
- **Errors, not silence:** show API errors inline (per ticker in tables, a banner per page). Keep the last good data
  when a poll fails (`useApi`).
- **Empty states say what to do next** ("Your watchlist is empty. Search for a stock and use ★ on its page.").
- **Loading:** pages render nothing until data or the session is known; no skeletons or spinners. Kept as is: single user, fast API.
- **Auth:** `Shell` redirects signed-out users to `/`; signed-in users skip sign-in.
- **Accessibility bar:** semantic tables, native inputs/buttons, visible focus border on inputs; losses also carry a minus
  sign, gains don't (colour is the main signal). Target: readable for the owner (good contrast, resizable text, keyboard use where easy); no formal WCAG work (Owner, 24 Dec 2026).
- Polling, not streaming: watchlist every 5 s, `/bot` every 30 s.

## Engineering design
- **Shape:** Next.js 16 (App Router; every page is a client component) on Vercel (Vercel team `karthik-c-rs-projects`, project `tradio`, deployed from GitHub; see FEATURES.md) → relative `/api/*` rewritten to the FastAPI
  backend on Fly.io (`NEXT_PUBLIC_API_URL`) → Supabase Postgres (schema `tradio`) and Angel One SmartAPI for quotes.
  Supabase Auth issues the JWT; the backend checks it with Supabase once per token.
- **Backend boundaries:** `app.py` (routes, auth, CORS, health) · `db.py` (frozen schema models, session) ·
  `prices.py` (Angel session, instruments snapshot, batch quotes, market hours) · `trade.py` (fills, portfolio,
  orders, P&L) · `test_tradio.py` (contract goldens + unit tests). Routes stay thin; logic goes in `prices`/`trade`.
- **One price path:** snapshot dict lookup → one batch `getMarketData` → price, with one deadline. No second quote
  path, no cache that can disagree with fills.
- **Correctness mechanics:** quote before opening the transaction; then lock user + holding rows (`FOR UPDATE`) and
  write balance, holding and order together.
- **Frontend boundaries:** `lib/api.ts` (types, `api()`, `prices()`, `inr()`), `lib/use-api.ts` (authed fetch +
  poll), `lib/auth.tsx` (session context), pages under `app/`, a few components.
- **Conventions:** fewest lines that do the job; a comment only says *why*; report `git diff --stat` and line count
  in commit bodies; tests use SQLite + fakes, never production.
- **Do not introduce:** new services or infra, ORMs/state libraries/UI kits, feature flags for off features,
  wrappers of wrappers, a second price source, schema changes, or new env var names without an owner decision.
